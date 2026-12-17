"""Local library and task-skill controls. No model requests on opening."""
import queue
import shutil
import threading

from PyQt5.QtCore import QTimer, Qt, QUrl
from PyQt5.QtGui import QDesktopServices
from PyQt5.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QFileDialog,
                            QHBoxLayout, QLabel, QPushButton, QVBoxLayout)

from core.knowledge_base import KnowledgeBase, ROOT, index_downloaded
from core.learning import load_settings, save_settings


class LearningDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("历年真题资料库与写作 / 翻译 Skill")
        self.resize(780, 420)
        self.busy = False
        self.results = queue.Queue()
        layout = QVBoxLayout(self)
        self.summary = QLabel()
        self.summary.setTextFormat(Qt.PlainText)
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        settings = load_settings()
        self.checks = {}
        labels = {"knowledge_enabled": "检索本地历年真题与解析（只发送少量相关片段）",
                  "skills_enabled": "加载写作 / 翻译专项 Skill",
                  "review_subjective": "专项复核写作 / 翻译（每组额外一次模型调用，使用套餐额度）"}
        for key, label in labels.items():
            check = QCheckBox(label)
            check.setChecked(settings[key])
            self.checks[key] = check
            layout.addWidget(check)
        row = QHBoxLayout()
        self.import_button = QPushButton("导入本地资料")
        self.rebuild_button = QPushButton("重建检索索引")
        report_button = QPushButton("打开资料目录")
        skills_button = QPushButton("打开 Skill 目录")
        for button in (self.import_button, self.rebuild_button, report_button, skills_button):
            row.addWidget(button)
        layout.addLayout(row)
        self.import_button.clicked.connect(self.import_files)
        self.rebuild_button.clicked.connect(lambda: self.run_index([]))
        report_button.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(ROOT / "knowledge"))))
        skills_button.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(ROOT / "skills"))))
        self.status = QLabel("历史解析可能存在错误；当前题干优先。资料库不会训练或修改 ChatGPT 模型。")
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.PlainText)
        layout.addWidget(self.status)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        self.buttons.button(QDialogButtonBox.Save).setText("保存设置")
        self.buttons.button(QDialogButtonBox.Cancel).setText("关闭")
        self.buttons.accepted.connect(self.save)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.timer.start(150)
        self.refresh_summary()

    def refresh_summary(self):
        try:
            stats = KnowledgeBase().stats()
            years = "\n".join(("四级" if level == "cet4" else "六级") + "：" + (", ".join(map(str, stats["years"].get(level, []))) or "尚无可检索文档") for level in ("cet4", "cet6"))
            self.summary.setText(f"可检索文档 {stats['documents']} 份，片段 {stats['chunks']} 个；待转换或部分无文本 {stats['needs_attention']} 份。\n{years}\n覆盖年份不代表每个考次、每套试卷都齐全，详见 knowledge/coverage.json。")
        except Exception:
            self.summary.setText("资料库暂不可读，请重建索引。")

    def import_files(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "选择真题或解析", "", "资料 (*.pdf *.docx *.doc *.rtf *.txt *.md)")
        if paths:
            self.run_index(paths)

    def run_index(self, paths):
        if self.busy:
            return
        self.busy = True
        self.import_button.setEnabled(False)
        self.rebuild_button.setEnabled(False)
        self.buttons.setEnabled(False)
        self.status.setText("正在解析并建立本地索引，不调用模型。扫描 PDF 需先 OCR，旧 DOC 可能需转为 DOCX。")

        def run():
            try:
                from pathlib import Path
                import hashlib
                local = ROOT / "knowledge/local"
                local.mkdir(parents=True, exist_ok=True)
                for value in paths:
                    source = Path(value)
                    digest = hashlib.sha256(source.read_bytes()).hexdigest()[:12]
                    target = local / digest / source.name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    if source.resolve() != target.resolve():
                        shutil.copy2(source, target)
                report = index_downloaded(progress=lambda message: self.results.put(("progress", message)))
                self.results.put(("done", f"索引完成：{report['indexed']} 份可检索，{report['needs_attention']} 份需检查。"))
            except Exception as exc:
                self.results.put(("done", "索引未完成：" + str(exc)[:200]))
        threading.Thread(target=run, daemon=True).start()

    def poll(self):
        while True:
            try:
                kind, message = self.results.get_nowait()
            except queue.Empty:
                return
            self.status.setText(message)
            if kind == "done":
                self.busy = False
                self.import_button.setEnabled(True)
                self.rebuild_button.setEnabled(True)
                self.buttons.setEnabled(True)
                self.refresh_summary()

    def save(self):
        save_settings({key: check.isChecked() for key, check in self.checks.items()})
        self.accept()

    def reject(self):
        if not self.busy:
            super().reject()

    def closeEvent(self, event):
        if self.busy:
            event.ignore()
        else:
            super().closeEvent(event)
