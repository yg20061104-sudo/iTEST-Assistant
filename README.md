# iTEST 助手

在 Windows 上用一个窗口管理英语练习、听力转写和答案复核。选好试卷后，助手会把生成的答案放进编辑窗口。你可以对照题干逐项修改选项、填空、作文和译文，再决定是否写入网页。

[下载源码](https://github.com/yg20061104-sudo/iTEST-Assistant/archive/refs/heads/main.zip) · [版本记录](https://github.com/yg20061104-sudo/iTEST-Assistant/releases) · [反馈问题](https://github.com/yg20061104-sudo/iTEST-Assistant/issues)

## 两次使用记录

项目作者使用助手完成了两次大学英语阶段测评。按平台成绩页记录，两次均为百分制。

| 测评 | 时间 | 得分 |
| --- | --- | ---: |
| 第一次行测 | 2026 年 10 月 | 86.46 / 100 |
| 第二次行测 | 2026 年 12 月 | **90.03 / 100** |

两次平均 **88.25 分**，第二次比第一次高 **3.57 分**。两次使用了不同试卷，人工修改的程度也没有单独记录。仅凭这两次成绩无法判断软件对得分的影响。

## 从听力到复核

- **听力**　FFmpeg 转换音频，Vosk 在本机分段转写。转写按音频编号排列，方便定位和核对。
- **阅读**　按题组处理文章和选项，结合原文检查否定、范围与因果关系。
- **写作和翻译**　[写作规则](skills/cet-writing/SKILL.md)检查文体、要点和词数，[翻译规则](skills/cet-translation/SKILL.md)检查漏译、术语和表达。开启专项复核会增加模型调用。
- **资料检索**　支持导入自己的 PDF、DOCX、TXT、Markdown 和 RTF 文件。SQLite 在本地检索相关段落，扫描件可选用 OCR。
- **人工确认**　预览窗口支持单选、多选、填空和长文本编辑。确认后程序检查选项和空白项，写入网页后回读控件。默认关闭自动交卷。

## 从源码启动

适用于 Windows x64。开发时使用 Python 3.12 和 Microsoft Edge。在仓库根目录打开 PowerShell，运行以下命令。

~~~powershell
py -3.12 -m venv .venv
& .\.venv\Scripts\python.exe -m pip install -r requirements-chatgpt.txt
& .\.venv\Scripts\python.exe main_gui.py
~~~

进入右侧「账号与设置」，在「账号」中添加 iTEST 账号，在「服务」中管理 ChatGPT 连接并测试模型。先用允许辅助工具的模拟练习检查页面适配。模型可用性取决于账号权限和网络连接。

听力功能需要自行准备 FFmpeg 和 Vosk 英语模型。将 ffmpeg.exe 和 ffprobe.exe 放入仓库根目录的 lib 文件夹，将模型解压到 model 文件夹，确保能看到 model/am/final.mdl。需要扫描件识别时，另行安装 requirements-ocr.txt 中的依赖。

## 数据和使用范围

模型请求会包含当前题目、相关听力转写及命中的参考片段。账号配置、授权和答题记录保存在本机 data 目录。反馈问题时请移除手机号、学号、登录链接和令牌。请遵守课程及平台对辅助工具的使用要求。

## 来源与许可

本项目由 [YDHusky/itest](https://github.com/YDHusky/itest) 的 gui 分支修改而来，基于提交 72e77fc。2026 年 12 月发布的修改包括桌面界面、答案编辑、听力处理、资料检索和 Windows 安装工具。项目代码沿用 [GNU AGPL v3](LICENSE)。

资料来源清单参考 [0609x/CET46-Resources](https://github.com/0609x/CET46-Resources)。公开版本提供源码和资料导入工具。试卷原件、语音模型及第三方程序的权利归各自权利人所有。
