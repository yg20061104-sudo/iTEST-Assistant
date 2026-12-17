"""Edit generated answers before the browser worker writes them."""

from parsel import Selector
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QLabel,
    QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit, QSplitter,
    QStackedWidget, QVBoxLayout, QWidget,
)

from core.answer_contract import AnswerValidationError, normalize_answers, parse_controls


def visible_text(node):
    return ' '.join(' '.join(node.xpath(
        './/text()[not(ancestor::script or ancestor::style)]').getall()).split())


def option_label(document, option, index):
    node = document.css(option['css'])[0]
    label = node.xpath('ancestor::label[1]')
    if not label and node.attrib.get('id'):
        label = document.xpath('//label[@for=$target]', target=node.attrib['id'])
    text = visible_text(label[0]) if label else ''
    if not text:
        text = (node.xpath('string(following-sibling::node()[normalize-space()][1])').get() or '').strip()
    letter = chr(ord('A') + index) if index < 26 else str(index + 1)
    return f'{letter} · {text}' if text else f'{letter} · 页面选项值 {option["value"]}'


class AnswerReviewDialog(QDialog):
    def __init__(self, html, answers, parent=None, *, submit_enabled=False, exam_name=''):
        super().__init__(parent)
        self.setWindowTitle('预览并修改答案')
        self.resize(920, 620)
        self.controls = parse_controls(html)
        self.reviewed_answers = None
        generated = {answer['control_id']: answer['ans'] for answer in answers}
        document = Selector(text=html)

        layout = QVBoxLayout(self)
        intro = QLabel(f'{exam_name}\n共 {len(self.controls)} 个答题项。选择左侧题目查看并修改，确认后才填写网页。')
        intro.setTextFormat(Qt.PlainText)
        intro.setWordWrap(True)
        layout.addWidget(intro)
        if submit_enabled:
            layout.addWidget(QLabel('本次任务已启用自动交卷，确认后将继续执行交卷设置。'))
        splitter = QSplitter(Qt.Horizontal)
        self.questions = QListWidget()
        self.pages = QStackedWidget()
        splitter.addWidget(self.questions)
        splitter.addWidget(self.pages)
        splitter.setStretchFactor(1, 1)
        layout.addWidget(splitter, 1)
        self.questions.currentRowChanged.connect(self.pages.setCurrentIndex)
        self.editors = []
        names = {'select': '单选', 'multi': '多选', 'input': '填空', 'write': '写作 / 翻译'}
        for index, control in enumerate(self.controls):
            self.questions.addItem(f'{index + 1}. {names[control["type"]]}')
            page = QWidget()
            panel = QVBoxLayout(page)
            node = document.css(control['selector'])[0]
            context = node.xpath('ancestor::*[contains(concat(" ",normalize-space(@class)," ")," itest-ques ")][1]')
            prompt = QPlainTextEdit(visible_text(context[0]) if context else '')
            prompt.setReadOnly(True)
            prompt.setPlaceholderText('页面未提供可提取的题干文字，请对照浏览器中的题目。')
            panel.addWidget(prompt, 1)
            panel.addWidget(QLabel('将填入的答案'))
            value = generated[control['id']]
            kind = control['type']
            if kind == 'select':
                editor = QComboBox()
                for offset, option in enumerate(control['options']):
                    editor.addItem(option_label(document, option, offset), option['value'])
                editor.setCurrentIndex(editor.findData(value))
            elif kind == 'multi':
                editor = QListWidget()
                editor.setSelectionMode(QAbstractItemView.NoSelection)
                for offset, option in enumerate(control['options']):
                    item = QListWidgetItem(option_label(document, option, offset), editor)
                    item.setData(Qt.UserRole, option['value'])
                    item.setCheckState(Qt.Checked if option['value'] in value else Qt.Unchecked)
            else:
                editor = QPlainTextEdit(value)
            panel.addWidget(editor)
            self.editors.append(editor)
            self.pages.addWidget(page)

        buttons = QDialogButtonBox()
        confirm = buttons.addButton('确认并填写', QDialogButtonBox.AcceptRole)
        confirm.setProperty('accent', True)
        cancel = buttons.addButton('取消填写', QDialogButtonBox.RejectRole)
        confirm.setAutoDefault(False)
        cancel.setDefault(True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.questions.setCurrentRow(0)

    def accept(self):
        answers = []
        for index, (control, editor) in enumerate(zip(self.controls, self.editors)):
            if control['type'] == 'select':
                value = editor.currentData()
            elif control['type'] == 'multi':
                value = [editor.item(row).data(Qt.UserRole) for row in range(editor.count())
                         if editor.item(row).checkState() == Qt.Checked]
            else:
                value = editor.toPlainText()
            if not value or (isinstance(value, str) and not value.strip()):
                self.questions.setCurrentRow(index)
                QMessageBox.warning(self, '请检查答案', f'第 {index + 1} 个答题项为空，请补齐后确认。')
                return
            answers.append({'id': control['id'], 'value': value})
        try:
            self.reviewed_answers = normalize_answers({'answers': answers}, self.controls)['ans']
        except AnswerValidationError as exc:
            QMessageBox.warning(self, '请检查答案', str(exc))
            return
        super().accept()
