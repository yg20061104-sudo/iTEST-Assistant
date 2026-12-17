"""Account UI for the official ChatGPT plan connection."""

import queue
import threading
import webbrowser

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout,
    QLabel, QMessageBox, QPushButton, QVBoxLayout, QWidget,
)

from chatgpt_plan import AccountManager, ChatGPTPlanClient, PlanError
from .main_window import MainWindow

PLAN_PREFIX = "chatgpt-plan://"


class ConnectionDialog(QDialog):
    def __init__(self, parent=None, manager=None):
        super().__init__(parent)
        self.manager = manager or AccountManager()
        self.selection = None
        self.setWindowTitle("连接 ChatGPT 账号额度")
        self.resize(660, 340)
        self._busy = False
        self._cancel = threading.Event()
        self._results = queue.Queue()
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("在 OpenAI 官方页面登录，并授权此本地应用使用你的 ChatGPT 额度。"))
        form = QFormLayout()
        self.accounts = QComboBox()
        self.models = QComboBox()
        form.addRow("ChatGPT 账号", self.accounts)
        form.addRow("可用模型", self.models)
        layout.addLayout(form)
        self.status = QLabel("尚未连接。首次使用请选择“新增账号”，然后继续登录。")
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        row = QHBoxLayout()
        self.connect_button = QPushButton("Continue with ChatGPT")
        self.refresh_button = QPushButton("刷新可用模型")
        self.test_button = QPushButton("测试连接（少量额度）")
        self.logout_button = QPushButton("断开所选账号")
        for button in (self.connect_button, self.refresh_button, self.test_button, self.logout_button):
            row.addWidget(button)
        layout.addLayout(row)
        usage = QPushButton("在 ChatGPT 管理额度和应用授权")
        usage.clicked.connect(lambda: webbrowser.open("https://chatgpt.com/#settings/Usage"))
        layout.addWidget(usage)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.use_button = self.buttons.button(QDialogButtonBox.Ok)
        self.use_button.setText("使用此账号和模型")
        self.buttons.button(QDialogButtonBox.Cancel).setText("关闭")
        layout.addWidget(self.buttons)
        self.connect_button.clicked.connect(self.login)
        self.refresh_button.clicked.connect(self.load_models)
        self.test_button.clicked.connect(self.test_connection)
        self.logout_button.clicked.connect(self.logout)
        self.accounts.currentIndexChanged.connect(self.account_changed)
        self.models.currentIndexChanged.connect(self.update_buttons)
        self.buttons.accepted.connect(self.accept_selection)
        self.buttons.rejected.connect(self.reject)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll_results)
        self.timer.start(100)
        self.refresh_accounts()

    def refresh_accounts(self, selected=None):
        self.accounts.blockSignals(True)
        self.accounts.clear()
        self.accounts.addItem("新增 ChatGPT 账号", None)
        for profile in self.manager.store.profiles():
            label = profile.get("email") or "ChatGPT 账号"
            label += " · " + profile["profile_id"][:6]
            if not profile.get("signed_in"):
                label += "（已断开）"
            self.accounts.addItem(label, profile["profile_id"])
        if selected:
            index = self.accounts.findData(selected)
            self.accounts.setCurrentIndex(max(0, index))
        self.accounts.blockSignals(False)
        self.account_changed()

    def account_changed(self):
        self.models.clear()
        profile_id = self.accounts.currentData()
        profile = next((p for p in self.manager.store.profiles() if p["profile_id"] == profile_id), None)
        if profile and profile.get("plan_enabled"):
            self.status.setText("已保存此账号的额度授权。点击“刷新可用模型”获取当前可选模型。")
        elif profile and profile.get("signed_in"):
            self.status.setText("已登录，但尚未授权此应用使用账号额度。可重新登录并检查授权。")
        else:
            self.status.setText("点击 Continue with ChatGPT，在官方页面完成登录授权。")
        self.update_buttons()

    def update_buttons(self):
        existing = bool(self.accounts.currentData())
        self.accounts.setEnabled(not self._busy)
        self.models.setEnabled(not self._busy)
        self.connect_button.setEnabled(not self._busy)
        self.refresh_button.setEnabled(existing and not self._busy)
        self.logout_button.setEnabled(existing and not self._busy)
        self.test_button.setEnabled(existing and bool(self.models.currentData()) and not self._busy)
        self.use_button.setEnabled(existing and bool(self.models.currentData()) and not self._busy)

    def job(self, task, done, message):
        if self._busy:
            return
        self._busy = True
        self._cancel.clear()
        self.status.setText(message)
        self.update_buttons()

        def run():
            try:
                self._results.put((done, task(), None))
            except Exception as exc:
                message = str(exc) if isinstance(exc, PlanError) else "连接操作失败，请检查网络或查看本地安装状态。"
                self._results.put((done, None, message))
        threading.Thread(target=run, daemon=True).start()

    def poll_results(self):
        try:
            done, value, error = self._results.get_nowait()
        except queue.Empty:
            return
        self._busy = False
        self.update_buttons()
        if error:
            self.status.setText(error)
        else:
            done(value)

    def login(self):
        profile_id = self.accounts.currentData()

        def connect():
            record = self.manager.login(profile_id, cancel=self._cancel)
            # Only non-secret connection state crosses into the UI.
            return {"profile_id": record["profile_id"], "enabled": "chatgpt.tokens.use.direct" in record["scopes"]}

        def connected(result):
            self.refresh_accounts(result["profile_id"])
            if result["enabled"]:
                self.load_models()
            else:
                self.status.setText("登录成功，但未获得套餐额度权限。请在 ChatGPT 中检查账号资格并重新授权。")
        self.job(connect, connected, "等待官方页面登录和授权（最多 3 分钟），可关闭本窗口取消等待。")

    def load_models(self):
        profile_id = self.accounts.currentData()
        if not profile_id:
            return

        def loaded(models):
            self.models.clear()
            for model in models:
                self.models.addItem(model["display_name"], model["slug"])
            self.status.setText("已连接，正在使用 ChatGPT 账号额度。请选择模型，可先测试连接。")
            self.update_buttons()
        self.job(lambda: ChatGPTPlanClient(profile_id, manager=self.manager).list_models(), loaded,
                 "正在读取此账号实际可用的模型…")

    def test_connection(self):
        profile_id, model = self.accounts.currentData(), self.models.currentData()
        client = ChatGPTPlanClient(profile_id, model, self.manager)
        self.job(lambda: client.generate("Reply briefly.", "Reply exactly: CONNECTED", self._cancel),
                 lambda text: self.status.setText("连接测试成功，已收到完整模型响应：" + text[:80]),
                 "正在进行一次简短调用，使用少量账号额度…")

    def logout(self):
        profile_id = self.accounts.currentData()

        def disconnected(confirmed):
            self.refresh_accounts(profile_id)
            self.status.setText("已断开并清除本地登录凭据。" if confirmed else
                                "本地登录凭据已清除，但未确认远端撤销。请在 ChatGPT 设置中断开此应用。")
        self.job(lambda: self.manager.logout(profile_id), disconnected, "正在断开此应用的授权…")

    def accept_selection(self):
        if self._busy or not self.models.currentData():
            return
        self.selection = {"profile_id": self.accounts.currentData(), "model": self.models.currentData(),
                          "name": self.models.currentText()}
        self.accept()

    def reject(self):
        self._cancel.set()
        super().reject()


class ChatGPTMainWindow(MainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("iTEST 助手 · ChatGPT 账号额度")
        service_page = QWidget()
        service_layout = QVBoxLayout(service_page)
        service_layout.setContentsMargins(0, 0, 0, 0)
        self.settings_tabs.addTab(service_page, "服务")
        self.plan_label = QLabel("ChatGPT：尚未选择账号和模型")
        self.plan_label.setTextFormat(Qt.PlainText)
        self.plan_label.setWordWrap(True)
        service_layout.addWidget(self.plan_label)
        button = QPushButton("管理 ChatGPT 连接")
        button.clicked.connect(self.open_chatgpt)
        service_layout.addWidget(button)
        self.learning_label = QLabel("历年真题资料库 · 写作 / 翻译 Skill")
        self.learning_label.setWordWrap(True)
        service_layout.addSpacing(4)
        service_layout.addWidget(self.learning_label)
        learning_button = QPushButton("资料库与专项设置")
        learning_button.clicked.connect(self.open_learning)
        service_layout.addWidget(learning_button)
        service_layout.addStretch()
        self.settings_tabs.setCurrentWidget(service_page)
        self.auto_submit.setChecked(False)
        self.enable_wait.setChecked(False)
        self.update_plan_label()
        self.update_learning_label()

    def open_learning(self):
        if self.current_worker and self.current_worker.isRunning():
            QMessageBox.information(self, "任务运行中", "请等待当前任务结束后修改资料库或复核设置。")
            return
        from .learning_dialog import LearningDialog
        LearningDialog(self).exec()
        self.update_learning_label()

    def update_learning_label(self):
        from core.knowledge_base import KnowledgeBase
        from core.learning import load_settings
        try:
            stats, settings = KnowledgeBase().stats(), load_settings()
            self.learning_label.setText(f"资料库：{stats['documents']} 份可检索 · Skill：{'开' if settings['skills_enabled'] else '关'} · 专项复核：{'开' if settings['review_subjective'] else '关'}")
        except Exception:
            self.learning_label.setText("请检查资料库 / Skill 设置")

    def open_chatgpt(self):
        if self.current_worker and self.current_worker.isRunning():
            QMessageBox.information(self, "任务运行中", "请先等待当前任务结束，再切换模型账号。")
            return
        dialog = ConnectionDialog(self)
        accepted = dialog.exec() == QDialog.Accepted
        self.update_plan_label()
        if not accepted or not dialog.selection:
            return
        selected = dialog.selection
        url = PLAN_PREFIX + selected["profile_id"]
        existing = next((m for m in self.config_manager.models if m.get("base_url") == url), None)
        values = {"name": "ChatGPT · " + selected["name"], "model": selected["model"],
                  "base_url": url, "api_key": "chatgpt-plan", "is_default": True}
        if existing:
            self.config_manager.update_model(existing["id"], **values)
        else:
            self.config_manager.add_model(**values)
        self._refresh_model_list()
        self._update_stats()
        self.update_plan_label()
        self._log("已选择 ChatGPT 账号额度模型：" + selected["name"])

    def _refresh_model_list(self):
        super()._refresh_model_list()
        if hasattr(self, "plan_label"):
            self.update_plan_label()

    def closeEvent(self, event):
        if self.current_worker and self.current_worker.isRunning():
            self.current_worker.stop()
            self._log("已请求停止当前任务，请等待操作结束后再关闭窗口。")
            event.ignore()
            return
        super().closeEvent(event)

    def update_plan_label(self):
        model = self.config_manager.get_default_model()
        if model and model.get("base_url", "").startswith(PLAN_PREFIX):
            profile_id = model["base_url"].split("://", 1)[1]
            profile = next((p for p in AccountManager().store.profiles() if p["profile_id"] == profile_id), None)
            if profile and profile.get("plan_enabled"):
                self.plan_label.setText("已选择 ChatGPT 账号额度 · " + model["model"])
            else:
                self.plan_label.setText("已保存模型选择，请重新连接 ChatGPT 账号")
        else:
            self.plan_label.setText("先连接 ChatGPT 账号额度，再选择模型")

    def _start_task(self):
        model = self.config_manager.get_default_model()
        if not model or not model.get("base_url", "").startswith(PLAN_PREFIX):
            QMessageBox.information(self, "连接 ChatGPT", "请先点击上方按钮，连接账号并选择可用模型。")
            return
        # Verify a locally stored grant before opening the iTEST attempt.
        try:
            profile = AccountManager().store.load(model["base_url"].split("://", 1)[1])
            if not profile.get("access_token") or "chatgpt.tokens.use.direct" not in profile.get("scopes", []):
                raise PlanError("账号尚未授权使用额度，请先在连接窗口重新登录。")
        except PlanError as exc:
            QMessageBox.information(self, "ChatGPT 授权", str(exc))
            return
        super()._start_task()
