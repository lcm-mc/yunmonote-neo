"""
Copyright (C) LCM_MC (https://github.com/lcm-mc/ https://gitee.com/liu-chimo/) 2022-2026

Copyright (C) LCMLCMLCM_ (https://github.com/LCMLCMLCMLCMM/) 2022-2023

Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.
"""

import sys
import os
import logging
import subprocess
import shutil
from PySide6.QtWidgets import *
from PySide6.QtGui import *
from PySide6.QtCore import *
from app.advanced_text_edit import *
from app.syntax_checker import *
from app.syntax_checker import SyntaxChecker
from app.config_manager import *
from app.plugin_manager import *
from app import plugin_manager
from app.system_integration import *
from language_manager import get_language_manager
from app.app_utils import run_in_background, clear_log_files, app_executable
from app.find_replace_dialog import FindReplaceDialog
from app.plugin_management_dialog import PluginManagementDialog


class MainWindow(QMainWindow):
    def __init__(self, file_to_open=None):
        super().__init__()
        self.system_monitor_timer = None
        self.version_label = None
        self.ram_cpu_label = None
        self.file_to_open = file_to_open
        #  获取全局语言管理器
        self.lang_mgr = get_language_manager()
        logging.info("正在初始化主窗口")            # 侬个小风树噶子桑句四宁过话咯那阿姆宗撒来撇恩子徐头刮起噶宁。
        self.initUI()
        logging.info("主窗口初始化完成")

    def initUI(self):
        self.setWindowTitle(self.lang_mgr.t('app', 'title', default='Yunmo Note'))
        logging.debug("设置窗口标题: %s", self.windowTitle())

        #  从配置中恢复窗口大小
        width = config_manager.get("window_width", 800)
        height = config_manager.get("window_height", 600)
        self.resize(width, height)
        logging.debug("窗口大小设置为: %dx%d", width, height)

        #  --- 多标签：每个打开的文档一个 EditorTabPage（输入框 + 它专属的实时预览） ---
        #  self.text_edit / self.preview_panel 始终指向“当前活动标签页”的对象，
        #  以便既有方法(保存/语法检查/查找等)无需改动即可作用于当前文档。


        #  插件面板：供 Node.js 插件添加 GUI 控件（全局，不被切标签影响）
        self.plugin_panel_container = QScrollArea()
        self.plugin_panel_container.setWidgetResizable(True)
        self.plugin_panel_widget = QWidget()
        self.plugin_panel_layout = QVBoxLayout(self.plugin_panel_widget)
        self.plugin_panel_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.plugin_panel_layout.addStretch(1)
        self.plugin_panel_container.setWidget(self.plugin_panel_widget)
        self.plugin_panel_container.setMinimumWidth(240)
        self.plugin_panel_container.setVisible(False)

        #  文档标签容器（无标签时显示欢迎页）
        self.tabs = QTabWidget()
        self.tabs.setTabsClosable(True)
        self.tabs.setMovable(True)
        self.tabs.tabCloseRequested.connect(self._close_tab)
        self.tabs.currentChanged.connect(self._on_tab_changed)

        #  欢迎页：无任何文档/设置标签时居中显示“早上/中午/晚上好，<用户名>”
        self.welcome_page = self._build_welcome_page()

        #  中央堆叠：0=文档工作区(tabs+插件)，1=欢迎页
        self.content_stack = QStackedWidget()
        self.workspace = QSplitter(Qt.Orientation.Horizontal)
        self.workspace.addWidget(self.tabs)
        self.workspace.addWidget(self.plugin_panel_container)
        self.workspace.setStretchFactor(0, 1)
        self.workspace.setStretchFactor(1, 0)
        self.content_stack.addWidget(self.workspace)     # index 0
        self.content_stack.addWidget(self.welcome_page)  # index 1
        self.setCentralWidget(self.content_stack)
        self.workspace.setSizes([1000, 0])

        #  不再自动创建“新建文件”空文档标签；标签页栏默认无标签(显示欢迎页)。
        self._titles_added = []       # 记录新建标签计数用于标题
        self._node_plugin_hosts = []
        self._doc_font = None
        logging.debug("多标签中央区域就绪（无默认空标签）")

        #  从配置中恢复字体设置，供后续新标签使用
        font_family = config_manager.get("font_family", "Microsoft YaHei")
        font_size = config_manager.get("font_size", 10)
        self._doc_font = QFont(font_family, font_size)

        #  初始展示欢迎页（除非带文件参数启动）
        self._refresh_central_view(show_welcome=self.file_to_open is None)
        #  无文档时给 self.text_edit 一个兜底空白编辑器，避免空引用
        if self.tabs.count() == 0:
            self.text_edit = self._blank_editor()
            self.preview_panel = None

        #  创建菜单栏
        self.createMenus()

        #  创建工具栏
        self.createToolBars()

        #  创建状态栏
        self.createStatusBar()

        #  设置窗口图标
        self.setWindowIcon(QIcon('favicon.ico'))
        logging.debug("窗口图标已设置")

        #  当前打开的文件路径
        self.current_file_path = ''

        #  应用全局 qss 样式（主题可由 config['theme'] 指定并在设置窗口中即时切换）。
        #  'default' 主题等价于 src/style.qss；其余预设位于 src/qss/*.qss。
        try:
            from app.settings_dialog import current_theme_safe, load_theme_qss
            theme = current_theme_safe()
            qss = load_theme_qss(theme) or ''
            app = QApplication.instance()
            if app is not None:
                app.setStyleSheet(qss)
                logging.debug("已应用主题样式: %s (%d 字符)", theme, len(qss))
            else:
                self.setStyleSheet(qss)
        except Exception:
            #  主题读取失败也保证后续 build 正常（清空样式兜底）
            try:
                app = QApplication.instance()
                if app:
                    app.setStyleSheet("")
                else:
                    self.setStyleSheet("")
            except Exception as err:
                logging.error(err)

        #  如果有指定文件需要打开，则打开它
        if self.file_to_open and os.path.exists(self.file_to_open):
            self.openSpecificFile(self.file_to_open)

    # ================= 欢迎页 & 中央视图切换 =================

    def _system_username(self):
        """返回当前系统用户名。"""
        try:
            import getpass
            name = getpass.getuser()
        except Exception:
            name = ''
        if not name:
            for var in ('USERNAME', 'USER', 'LOGNAME'):
                try:
                    v = os.environ.get(var)
                    if v:
                        name = v
                        break
                except Exception:
                    pass
        return name or ''

    def _greeting_text(self):
        """按系统时间返回问候语前缀：<12 早上好 / <18 中午好 / 其余晚上好。"""
        try:
            import datetime
            hour = datetime.datetime.now().hour
        except Exception:
            hour = 12
        if hour < 11:
            return self.lang_mgr.t('welcome', 'morning', default='早上好')
        if hour < 16:
            return self.lang_mgr.t('welcome', 'noon', default='中午好')
        return self.lang_mgr.t('welcome', 'evening', default='晚上好')

    def _build_welcome_page(self):
        """构造居中欢迎页：'早上/中午/晚上好，<用户名>'。"""
        page = QWidget()
        lay = QVBoxLayout(page)
        greet = self._greeting_text()
        user = self._system_username()
        text = f'{greet}，{user}' if user else greet
        label = QLabel(text, page)
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        label.setObjectName('welcomeGreetingLabel')
        label.setStyleSheet(
            'font-size: 34pt; font-weight: 600; color: palette(WindowText); background: transparent;')
        lay.addStretch(2)
        lay.addWidget(label)
        lay.addStretch(3)
        self.welcome_label = label
        return page

    def _refresh_central_view(self, show_welcome=None):
        """根据当前是否有标签决定显示工作区(tabs)还是欢迎页。

        show_welcome 可显式指定；否则：无任何标签，且没有可见的插件面板时
        才显示欢迎页，否则显示工作区（保证插件面板/欢迎页不会互相遮挡）。
        """
        if not hasattr(self, 'content_stack'):
            return
        if show_welcome is None:
            panel_visible = bool(
                getattr(self, 'plugin_panel_container', None) is not None
                and self.plugin_panel_container.isVisible()
                and self.plugin_panel_container.isVisibleTo(self.content_stack))
            show_welcome = self.tabs.count() == 0 and not panel_visible
        if show_welcome:
            self.content_stack.setCurrentWidget(self.welcome_page)
        else:
            self.content_stack.setCurrentWidget(self.workspace)

    def _welcome_if_empty(self):
        """当且仅当既无文档也无设置页时回到欢迎页。"""
        self._refresh_central_view()

    # ================= 多标签页辅助 =================

    def _new_editor(self):
        """创建一个新 AdvancedTextEdit，并应用当前文档字体。"""
        ed = AdvancedTextEdit()
        try:
            if getattr(self, '_doc_font', None):
                ed.setFont(self._doc_font)
        except Exception:
            pass
        return ed

    def _blank_editor(self):
        """供“无任何打开文件”状态使用的兜底编辑器（不加入标签，避免空引用崩溃）。"""
        if getattr(self, '_blank_editor_obj', None) is None:
            self._blank_editor_obj = AdvancedTextEdit()
        return self._blank_editor_obj

    def _make_page(self, editor=None):
        """用一个编辑器创建一个 EditorTabPage（输入框 + 它专属的实时预览）。"""
        from app.preview_window import EditorTabPage
        editor = editor or self._new_editor()
        page = EditorTabPage(editor)
        try:
            editor.syntax_check_result.connect(self.on_syntax_check_result)
            editor.cursorPositionChanged.connect(self.updateCursorPosition)
        except Exception:
            pass
        return page, editor

    def _add_new_document_tab(self, msg_new='新建文件'):
        """追加一个空白文档标签并激活。"""
        page, editor = self._make_page()
        n = len(self._titles_added) + 1
        self._titles_added.append(n)
        title = f'{msg_new} {n}' if n > 1 else msg_new
        self.tabs.addTab(page, title)
        self._refresh_central_view(show_welcome=False)
        self.tabs.setCurrentWidget(page)
        self._activate_page(page)
        editor.current_file_path = ''
        self.current_file_path = ''
        self._update_window_title_from_state()
        return editor

    def _activate_page(self, page=None):
        """使 self.text_edit / self.preview_panel 指向当前标签页对象。

        既有方法（保存、语法检查、查找、预览等）均通过这两个属性作用于当前文档。
        """
        if page is None:
            idx = self.tabs.currentIndex()
            page = self.tabs.widget(idx) if idx >= 0 else None
        if page is None:
            return
        self._page_widget = page
        self.text_edit = getattr(page, 'source', None) or self.text_edit
        self._page_text_edit = self.text_edit
        self.preview_panel = getattr(page, 'preview_panel', None)
        self._page_preview_panel = self.preview_panel
        if self.preview_panel is not None:
            self.preview_panel.refresh_current()
            # 工具栏“预览”开关状态跟随当前页
            if getattr(self, 'preview_btn', None) is not None:
                self.preview_btn.blockSignals(True)
                self.preview_btn.setChecked(self.preview_panel.isVisible())
                self.preview_btn.blockSignals(False)

    def _on_tab_changed(self, index):
        """切换标签页：若切到设置页则停在那里；否则 re-point 活动编辑器/面板到该文档页并同步 UI。"""
        if index < 0:
            return
        page = self.tabs.widget(index)
        if page is None:
            return
        if self.is_settings_page_obj(page):
            # 设置页不改变当前文档焦点
            self._settings_active = True
            try:
                self.settings_page_is_active = True
            except Exception:
                pass
            return
        self._settings_active = False
        try:
            self.settings_page_is_active = False
        except Exception:
            pass
        self._activate_page(page)
        try:
            fmt = self.text_edit.get_current_file_format()
        except Exception:
            fmt = 'text'
        try:
            self.format_label.setText(f"{self.lang_mgr.t('status_bar', 'format')}: {fmt}")
        except Exception:
            pass
        try:
            self.updateCursorPosition()
        except Exception:
            pass
        self._update_window_title_from_state()
        logging.debug('切换到标签页 %d (%s)', index, self.tabs.tabText(index))

    def is_settings_page_obj(self, page):
        return page is getattr(self, '_settings_page', None)

    def _update_window_title_from_state(self):
        """根据当前标签内容刷新主窗口标题。"""
        appname = '云墨笔记'
        try:
            appname = self.lang_mgr.t('app', 'window_title', default='云墨笔记')
        except Exception:
            pass
        path = getattr(self, 'current_file_path', '')
        editor = self.get_current_editor()
        if not path and editor is not None and getattr(editor, 'current_file_path', ''):
            path = editor.current_file_path
        idx = self.tabs.currentIndex()
        tab_title = self.tabs.tabText(idx) if idx >= 0 else ''
        shown = path if path else tab_title
        self.setWindowTitle(f'{appname} - {shown}')

    def _tab_title_for_path(self, path):
        """由文件路径生成标签标题。"""
        return os.path.basename(path)

    def _settings_active_check(self):
        return bool(getattr(self, '_settings_active', False))

    def _close_tab(self, index):
        """关闭指定标签页；设置页与文档都可关；若关空标签则显示欢迎页。"""
        if not (0 <= index < self.tabs.count()):
            return
        target = self.tabs.widget(index)
        was_settings = self.is_settings_page_obj(target)
        # 先切到该页，统一走 _close_active_tab；设置页需允许真正移除
        self.tabs.setCurrentIndex(index)
        # settings 页 special removal: 不触发保存询问
        if was_settings:
            self._settings_active = True   # 让 _close_active_tab 走设置分支
        self._close_active_tab()
        if was_settings:
            self._settings_active = False

    def _close_active_tab(self):
        """关闭当前标签页(含设置页/文档)。关闭后若标签清空则退回欢迎页。"""
        # 设置页：只移除设置页，不关闭任何文档
        if self._settings_active_check():
            idx = self.tabs.currentIndex()
            sp = self.tabs.widget(idx) if idx >= 0 else None
            if sp is not None:
                self.tabs.removeTab(idx)
                sp.deleteLater()
            self._settings_page = None
            self._settings_dialog_ref = None
            self._settings_active = False
            if self.tabs.count():
                self.tabs.setCurrentIndex(min(idx, self.tabs.count() - 1))
                self._activate_page()
                self._refresh_central_view(show_welcome=False)
            else:
                self.text_edit = self._blank_editor()
                self._page_text_edit = self.text_edit
                self.preview_panel = None
                self._refresh_central_view(show_welcome=True)
                self.setWindowTitle(self.lang_mgr.t('app', 'title', default='云墨笔记'))
            self._update_window_title_from_state()
            return

        idx = self.tabs.currentIndex()
        if idx < 0:
            self._refresh_central_view(show_welcome=True)
            self._update_window_title_from_state()
            return
        editor = self.get_current_editor()
        if editor is not None and getattr(editor, 'document', None) and editor.document().isModified():
            res = QMessageBox.question(
                self, self.lang_mgr.t('dialogs', 'save_file', default='保存'),
                self.lang_mgr.t('messages', 'save_before_close', default='文件已修改，是否保存？'),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes)
            if res == QMessageBox.StandardButton.Yes:
                # 同步保存到落盘后再关闭标签，避免后台异步保存与 removeTab/deleteLater
                # 竞争（后台线程访问已删除对象 / 数据未落盘）。
                path = getattr(editor, 'current_file_path', '') or ''
                if not path:
                    file_path, _ = QFileDialog.getSaveFileName(
                        self, self.lang_mgr.t('dialogs', 'save_file'), '',
                        self._getFileFilters())
                    if not file_path:
                        return  # 用户取消另存为 → 放弃关闭
                    path = file_path
                if not editor.save_file(path):
                    QMessageBox.warning(
                        self, self.lang_mgr.t('messages', 'warning', default='警告'),
                        self.lang_mgr.t('messages', 'file_save_failed', default='保存文件失败'))
                    return  # 保存失败 → 不关闭
                editor.current_file_path = path
        page = self.tabs.widget(idx)
        self.tabs.removeTab(idx)
        if page is not None:
            page.deleteLater()
        # 若还有标签，切到相邻；否则退回欢迎页
        if self.tabs.count():
            self.tabs.setCurrentIndex(min(idx, self.tabs.count() - 1))
            self._activate_page()
            self._refresh_central_view(show_welcome=False)
        else:
            self.text_edit = self._blank_editor()
            self._page_text_edit = self.text_edit
            self.preview_panel = None
            self._refresh_central_view(show_welcome=True)
            self.setWindowTitle(self.lang_mgr.t('app', 'title', default='云墨笔记'))
        self._update_window_title_from_state()

    def get_current_editor(self):
        """返回当前活动标签页的编辑器。

        直接以 tabs 的当前页为准，避免 `self._page_text_edit` 在标签被关闭后
        仍指向已 deleteLater() 的旧编辑器（那会导致对已销毁 C++ 对象调用方法，
        在 PySide6 中抛 RuntimeError: Internal C++ object already deleted）。
        """
        idx = self.tabs.currentIndex()
        if idx >= 0:
            page = self.tabs.widget(idx)
            editor = getattr(page, 'source', None)
            if editor is not None:
                return editor
        # 当前页不是文档页（设置页/欢迎页/无标签）：退回兜底编辑器
        return getattr(self, 'text_edit', None)

    #  ---- 针对当前标签的编辑器操作代理（供菜单/工具栏绑定，切换标签后仍指向当前编辑器） ----
    def undo_current(self):
        ed = self.get_current_editor()
        if ed is not None:
            ed.undo()

    def redo_current(self):
        ed = self.get_current_editor()
        if ed is not None:
            ed.redo()

    def cut_current(self):
        ed = self.get_current_editor()
        if ed is not None:
            ed.cut()

    def copy_current(self):
        ed = self.get_current_editor()
        if ed is not None:
            ed.copy()

    def paste_current(self):
        ed = self.get_current_editor()
        if ed is not None:
            ed.paste()

    def select_all_current(self):
        ed = self.get_current_editor()
        if ed is not None:
            ed.selectAll()

    def get_current_preview_panel(self):
        return getattr(self, '_page_preview_panel', None)

    def get_current_splitter(self):
        page = getattr(self, '_page_widget', None)
        return getattr(page, 'splitter', None) if page is not None else None

    def any_editor(self):
        """返回第一个文档标签页的编辑器；无标签或首标签是设置页时返回 None。

        注意：tabs 的第 0 个标签可能是设置页（没有 .source），且无标签时
        `self.tabs.widget(0)` 返回 None —— 原实现直接对 None 取属性会抛
        AttributeError，导致调用方（插件/脚本）崩溃。
        """
        if not self.tabs.count():
            return None
        for i in range(self.tabs.count()):
            editor = getattr(self.tabs.widget(i), 'source', None)
            if editor is not None:
                return editor
        return None

    # ================= 设置做成标签页（不再单独弹窗） =================

    def _open_settings_page(self, page=None):
        """打开设置页：以标签形式打开（懒建一次），并切到工作区。

        page 可为 theme/font/plugin/assoc/language/lt/log/misc，省略则保留上次所在页。
        """
        # 懒创建唯一的设置页标签
        if getattr(self, '_settings_page', None) is None:
            from app.settings_dialog import SettingsDialog
            settings_dlg = SettingsDialog(parent=self)
            settings_dlg.setWindowFlags(settings_dlg.windowFlags() &
                                        ~Qt.WindowType.Window &
                                        ~Qt.WindowType.Dialog)  # 去掉顶层/对话框壳
            settings_dlg.setWindowFlags(settings_dlg.windowFlags() | Qt.WindowType.Widget)
            settings_dlg.setParent(self)
            settings_dlg.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
            self._settings_dialog_ref = settings_dlg   # 防 GC
            # 页内“关闭”：仅重绑设置页自己的关闭按钮，不要误伤其他按钮的 clicked 信号。
            try:
                settings_dlg.close_btn.clicked.disconnect()
            except TypeError:
                pass
            except Exception:
                pass
            settings_dlg.close_btn.clicked.connect(self._close_settings_tab_by_button)
            self._settings_page = settings_dlg
            self.tabs.addTab(settings_dlg, self.lang_mgr.t('menus', 'settings', default='设置'))
        # 切换为工作区并选中设置页
        self._refresh_central_view(show_welcome=False)
        i = self.tabs.indexOf(self._settings_page)
        if i >= 0:
            self.tabs.setCurrentIndex(i)
        else:
            try:
                self._settings_page.reload_all()
            except Exception:
                pass
        if page:
            try:
                self._settings_page.select_page(page)
            except Exception:
                logging.exception("切换设置页失败: %s", page)

    def _close_settings_tab_by_button(self):
        """设置页内“关闭”按钮：关闭设置标签页(可再次打开)。"""
        if getattr(self, '_settings_page', None) is not None:
            i = self.tabs.indexOf(self._settings_page)
            if i >= 0:
                self._close_tab(i)

    def _back_to_documents(self):
        """设置页“关闭”回到最近一个文档标签/欢迎页。"""
        if getattr(self, '_settings_page', None) is not None:
            i = self.tabs.indexOf(self._settings_page)
            if i >= 0:
                self._close_tab(i)
                return
        if self.tabs.count() == 0:
            self._refresh_central_view(show_welcome=True)
        else:
            self._refresh_central_view(show_welcome=False)

    def createMenus(self):
        logging.debug("开始创建菜单栏")
        menubar = self.menuBar()

        #  文件菜单
        file_menu = menubar.addMenu(self.lang_mgr.t('menus', 'file'))

        #  新建文件
        new_action = QAction(self.lang_mgr.t('file_menu', 'new'), self)
        new_action.setShortcut('Ctrl+N')
        new_action.triggered.connect(self.newFile)
        file_menu.addAction(new_action)
        # 我不要上学
        #  打开文件
        open_action = QAction(self.lang_mgr.t('file_menu', 'open'), self)
        open_action.setShortcut('Ctrl+O')
        open_action.triggered.connect(self.openFile)
        file_menu.addAction(open_action)

        #  保存文件
        save_action = QAction(self.lang_mgr.t('file_menu', 'save'), self)
        save_action.setShortcut('Ctrl+S')
        save_action.triggered.connect(self.saveFile)
        file_menu.addAction(save_action)

        #  另存为
        save_as_action = QAction(self.lang_mgr.t('file_menu', 'save_as'), self)
        save_as_action.setShortcut('Ctrl+Shift+S')
        save_as_action.triggered.connect(self.saveAsFile)
        file_menu.addAction(save_as_action)

        #  最近打开的文件
        file_menu.addSeparator()
        recent_menu = file_menu.addMenu(self.lang_mgr.t('file_menu', 'recent_files'))
        #  保存引用，便于打开/保存文件后刷新该列表（否则一直是启动时的快照）
        self._recent_menu = recent_menu
        self.updateRecentFilesMenu(recent_menu)

        #  分割线
        file_menu.addSeparator()

        #  关闭标签页（多标签）
        close_tab_action = QAction(self.lang_mgr.t('file_menu', 'close_tab', default='关闭标签页'), self)
        close_tab_action.setShortcut('Ctrl+Shift+W')
        close_tab_action.triggered.connect(self._close_active_tab)
        file_menu.addAction(close_tab_action)

        #  退出
        exit_action = QAction(self.lang_mgr.t('file_menu', 'exit'), self)
        exit_action.setShortcut('Ctrl+Q')

        # C你M的华*
        exit_action.triggered.connect(self.close)
        file_menu.addAction(exit_action)

        #  编辑菜单
        edit_menu = menubar.addMenu(self.lang_mgr.t('menus', 'edit'))

        #  撤销
        undo_action = QAction(self.lang_mgr.t('edit_menu', 'undo'), self)
        undo_action.setShortcut('Ctrl+Z')
        undo_action.triggered.connect(self.undo_current)
        edit_menu.addAction(undo_action)

        #  重做
        redo_action = QAction(self.lang_mgr.t('edit_menu', 'redo'), self)
        redo_action.setShortcut('Ctrl+Y')
        redo_action.triggered.connect(self.redo_current)
        edit_menu.addAction(redo_action)    # 傻*学校提前开学

        #  分割线
        edit_menu.addSeparator()

        #  剪切
        cut_action = QAction(self.lang_mgr.t('edit_menu', 'cut'), self)
        cut_action.setShortcut('Ctrl+X')
        cut_action.triggered.connect(self.cut_current)
        edit_menu.addAction(cut_action)

        #  复制
        copy_action = QAction(self.lang_mgr.t('edit_menu', 'copy'), self)
        copy_action.setShortcut('Ctrl+C')
        copy_action.triggered.connect(self.copy_current)
        edit_menu.addAction(copy_action)

        #  粘贴
        paste_action = QAction(self.lang_mgr.t('edit_menu', 'paste'), self)
        paste_action.setShortcut('Ctrl+V')
        paste_action.triggered.connect(self.paste_current)
        edit_menu.addAction(paste_action)

        #  全选
        select_all_action = QAction(self.lang_mgr.t('edit_menu', 'select_all'), self)
        select_all_action.setShortcut('Ctrl+A')
        # 中国人能飞~中国人能飞~黄皮肤才对~讲中文才飞~
        select_all_action.triggered.connect(self.select_all_current)
        edit_menu.addAction(select_all_action)

        #  查找
        find_action = QAction(self.lang_mgr.t('edit_menu', 'find', default='查找'), self)
        find_action.setShortcut('Ctrl+F')
        find_action.triggered.connect(self.findText)
        edit_menu.addAction(find_action)

        #  替换
        replace_action = QAction(self.lang_mgr.t('edit_menu', 'replace', default='替换'), self)
        replace_action.setShortcut('Ctrl+H')
        replace_action.triggered.connect(self.replaceText)
        edit_menu.addAction(replace_action)

        #  注：字体、主题、插件、文件关联(默认打开方式)、语言、日志等设置已统一迁移
        #  到单独设置窗口（见 _createSettingsCorner / SettingsDialog）。
        self._createSettingsCorner()
        self._createPluginMenu()
        logging.debug("菜单栏创建完成")

    def _createPluginMenu(self):
        """创建「插件」菜单（插件面板开关、管理、加载、运行、帮助）。"""
        try:
            menubar = self.menuBar()
            plugin_menu = menubar.addMenu(self.lang_mgr.t('menus', 'plugin', default='插件'))
            toggle_action = QAction(self.lang_mgr.t('plugin_menu', 'toggle_panel', default='显示/隐藏插件面板'), self)
            toggle_action.setShortcut('Ctrl+Shift+E')
            toggle_action.triggered.connect(self.togglePluginPanel)
            plugin_menu.addAction(toggle_action)
            manage_action = QAction(self.lang_mgr.t('plugin_menu', 'manage_plugins', default='插件管理'), self)
            manage_action.triggered.connect(self.openPluginManager)
            plugin_menu.addAction(manage_action)
            plugin_menu.addSeparator()
            load_action = QAction(self.lang_mgr.t('plugin_menu', 'load_plugin', default='加载插件'), self)
            load_action.triggered.connect(self.loadPlugin)
            plugin_menu.addAction(load_action)
            exec_action = QAction(self.lang_mgr.t('plugin_menu', 'exec_plugin', default='执行插件'), self)
            exec_action.triggered.connect(self.executePlugin)
            plugin_menu.addAction(exec_action)
            open_dir_action = QAction(self.lang_mgr.t('plugin_menu', 'open_plugin_dir', default='打开插件目录'), self)
            open_dir_action.triggered.connect(self.openPluginFolder)
            plugin_menu.addAction(open_dir_action)
            plugin_menu.addSeparator()
            help_action = QAction(self.lang_mgr.t('plugin_menu', 'plugin_help', default='插件帮助'), self)
            help_action.triggered.connect(self.showPluginHelp)
            plugin_menu.addAction(help_action)
        except Exception:
            logging.exception("创建插件菜单失败")

    def _createSettingsCorner(self):
        """在菜单栏最右侧放置“设置”图标入口（assets/settings.jpg）。

        图片文件（src/assets/settings.jpg）可能暂不存在，届时退回文字入口，
        用户自行放入图片后自动生效。
        """
        from app.settings_dialog import get_theme_icon_path

        icon_path = get_theme_icon_path()

        #  菜单栏最右侧使用 cornerWidget 承载图标按钮，保持原生菜单布局不被挤占。
        corner_container = QWidget(self)
        corner_layout = QHBoxLayout(corner_container)
        corner_layout.setContentsMargins(0, 0, 6, 0)
        corner_layout.setSpacing(0)

        self.settings_btn = QToolButton(corner_container)
        self.settings_btn.setObjectName('settingsEntryButton')
        self.settings_btn.setToolTip(self.lang_mgr.t('menus', 'settings', default='设置'))
        self.settings_btn.setText(self.lang_mgr.t('menus', 'settings', default='设置'))
        self.settings_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        if os.path.exists(icon_path):
            self.settings_btn.setIcon(QIcon(icon_path))
            self.settings_btn.setIconSize(QSize(20, 20))
            self.settings_btn.setText('')
            self.settings_btn.setFixedSize(32, 32)
            self.settings_btn.setAutoRaise(True)
        else:
            logging.debug('设置图标尚不存在，使用文字入口: %s', icon_path)
            self.settings_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.settings_btn.clicked.connect(self._open_settings_page)
        corner_layout.addWidget(self.settings_btn)

        self.menuBar().setCornerWidget(corner_container, Qt.Corner.TopRightCorner)
        corner_container.setVisible(True)
        logging.debug("已完成设置入口（菜单栏最右侧）")

        #  记录图标路径供外部使用（如测试/主题刷新）
        self._settings_icon_path = icon_path

    def _getFileFilters(self):
        """获取文件过滤器字符串"""
        return (
            self.lang_mgr.t('file_filters', 'all_supported') + ';;' +
            self.lang_mgr.t('file_filters', 'json') + ';;' +
            self.lang_mgr.t('file_filters', 'yaml') + ';;' +
            self.lang_mgr.t('file_filters', 'xml') + ';;' +
            self.lang_mgr.t('file_filters', 'html') + ';;' +
            self.lang_mgr.t('file_filters', 'css') + ';;' +
            self.lang_mgr.t('file_filters', 'qss') + ';;' +
            self.lang_mgr.t('file_filters', 'markdown') + ';;' +
            self.lang_mgr.t('file_filters', 'ini') + ';;' +
            self.lang_mgr.t('file_filters', 'log') + ';;' +
            self.lang_mgr.t('file_filters', 'dat') + ';;' +
            self.lang_mgr.t('file_filters', 'text') + ';;' +
            self.lang_mgr.t('file_filters', 'docx', default='Word 文档 (*.doc *.docx *.docm *.dotx)') + ';;' +
            self.lang_mgr.t('file_filters', 'python') + ';;' +
            self.lang_mgr.t('file_filters', 'javascript') + ';;' +
            self.lang_mgr.t('file_filters', 'vbs') + ';;' +
            self.lang_mgr.t('file_filters', 'bat') + ';;' +
            self.lang_mgr.t('file_filters', 'all_files')
        )
            # 你为什么要来看我这猎奇代码
    def _getPluginFilters(self):
        """获取插件文件过滤器字符串"""
        return (
            self.lang_mgr.t('file_filters', 'plugin_files') + ';;' +
            self.lang_mgr.t('file_filters', 'javascript') + ';;' +
            self.lang_mgr.t('file_filters', 'qt_style') + ';;' +
            self.lang_mgr.t('file_filters', 'all_files')
        )

    def changeLanguage(self, language_code:str):
        """切换语言并立即重启应用，避免弹框阻塞导致看起来像“点击了但没有反应”。"""
        logging.info("用户切换语言: %s", language_code)
        if not self.lang_mgr.change_language(language_code):
            logging.warning("语言切换失败: %s", language_code)
            return

        config_manager.set("language", language_code)
        logging.info("语言已写入配置，准备立即重启应用: %s", language_code)

        try:
            self.stopActivePlugins()
        except Exception:
            logging.exception("切换语言时停止插件失败")

        # 立即重启，不再弹出模态消息框阻塞主事件循环；否则点击后会出现
        # “看起来没有反应”的假象，且新进程启动会被延后。
        try:
            cmd = [app_executable()] + sys.argv[1:]
            if not cmd or not cmd[0]:
                cmd = [sys.argv[0]] if sys.argv else []
            if cmd:
                subprocess.Popen(cmd, cwd=os.getcwd(), close_fds=True)
                logging.info("已发起重启命令: %s", cmd)
        except Exception:
            logging.exception("语言切换后重启应用失败")

        try:
            app = QApplication.instance()
            if app is not None:
                app.closeAllWindows()
                app.quit()
        except Exception:
            logging.exception("退出当前 Qt 应用失败")

        try:
            self.close()
        except Exception:
            pass

    def createToolBars(self):
        logging.debug("开始创建工具栏")
        #  主工具栏
        toolbar = self.addToolBar('Main')

        #  新建
        new_btn = QAction(self.lang_mgr.t('toolbar', 'new'), self)
        new_btn.triggered.connect(self.newFile)
        toolbar.addAction(new_btn)

        #  打开
        open_btn = QAction(self.lang_mgr.t('toolbar', 'open'), self)
        open_btn.triggered.connect(self.openFile)    # 你知道吗这行代码是作者穿女装写的
        toolbar.addAction(open_btn)

        #  保存
        save_btn = QAction(self.lang_mgr.t('toolbar', 'save'), self)
        save_btn.triggered.connect(self.saveFile)
        toolbar.addAction(save_btn)

        #  分割线
        toolbar.addSeparator()

        #  撤销
        undo_btn = QAction(self.lang_mgr.t('toolbar', 'undo'), self)
        undo_btn.triggered.connect(self.undo_current)
        toolbar.addAction(undo_btn)

        #  重做
        redo_btn = QAction(self.lang_mgr.t('toolbar', 'redo'), self)
        redo_btn.triggered.connect(self.redo_current)
        toolbar.addAction(redo_btn)

        #  分割线
        toolbar.addSeparator()

        #  剪切
        cut_btn = QAction(self.lang_mgr.t('toolbar', 'cut'), self)
        cut_btn.triggered.connect(self.cut_current)

        toolbar.addAction(cut_btn)

        #  复制
        copy_btn = QAction(self.lang_mgr.t('toolbar', 'copy'), self)
        copy_btn.triggered.connect(self.copy_current)
        toolbar.addAction(copy_btn)

        #  粘贴
        paste_btn = QAction(self.lang_mgr.t('toolbar', 'paste'), self)
        paste_btn.triggered.connect(self.paste_current)
        toolbar.addAction(paste_btn)

        #  查找 / 替换
        find_btn = QAction(self.lang_mgr.t('toolbar', 'find', default='查找'), self)
        find_btn.triggered.connect(self.findText)
        toolbar.addAction(find_btn)

        replace_btn = QAction(self.lang_mgr.t('toolbar', 'replace', default='替换'), self)
        replace_btn.triggered.connect(self.replaceText)
        toolbar.addAction(replace_btn)

        #  语法检查按钮
        syntax_check_btn = QAction(self.lang_mgr.t('toolbar', 'syntax_check'), self)
        syntax_check_btn.triggered.connect(self.performSyntaxCheck)
        toolbar.addAction(syntax_check_btn)

        #  预览开关（唯一入口）：显示/隐藏内嵌 QToolBox 实时预览面板
        self.preview_btn = QAction(self.lang_mgr.t('toolbar', 'preview'), self)
        self.preview_btn.setCheckable(True)
        self.preview_btn.triggered.connect(self.toggle_preview)
        toolbar.addAction(self.preview_btn)
        logging.debug("工具栏创建完成")

    def createStatusBar(self):
        logging.debug("开始创建状态栏")
        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)

        #  添加状态标签
        self.status_label = QLabel(self.lang_mgr.t('status_bar', 'ready'))
        self.status_bar.addWidget(self.status_label)

        #  添加文件格式信息
        self.format_label = QLabel(f"{self.lang_mgr.t('status_bar', 'format')}: {self.lang_mgr.t('formats','text', default='文本')}")
        self.status_bar.addWidget(self.format_label)
        # 你是Gay吗

        # 添加光标位置信息
        self.cursor_pos_label = QLabel(self.lang_mgr.t('status_bar', 'line_col', line=1, col=1))
        self.status_bar.addPermanentWidget(self.cursor_pos_label)

        # 添加版本信息标签
        self.version_label = QLabel()
        self.update_version_info()
        self.status_bar.addPermanentWidget(self.version_label)

        # 添加 RAM 和 CPU 使用率标签
        self.ram_cpu_label = QLabel()
        self.status_bar.addPermanentWidget(self.ram_cpu_label)

        # LanguageTool 引擎下载进度条（默认隐藏，仅在下载/解包时出现）
        self.lt_progress_label = QLabel()
        self.lt_progress_bar = QProgressBar()
        self.lt_progress_bar.setRange(0, 100)
        self.lt_progress_bar.setValue(0)
        self.lt_progress_bar.setFixedWidth(180)
        self.lt_progress_bar.setTextVisible(True)
        self.lt_progress_label.setVisible(False)
        self.lt_progress_bar.setVisible(False)
        self.status_bar.addPermanentWidget(self.lt_progress_label)
        self.status_bar.addPermanentWidget(self.lt_progress_bar)
        self._lt_progress_active = False
        self._lt_progress_timer = QTimer(self)
        self._lt_progress_timer.setInterval(300)
        self._lt_progress_timer.timeout.connect(self._update_lt_download_progress)

        # 每个标签的编辑器将在 _make_page 里连接 cursorPositionChanged

        # 启动系统监控定时器
        self.start_system_monitoring()
        logging.debug("状态栏创建完成")

    def _update_lt_download_progress(self):
        """状态栏 LanguageTool 下载进度刷新（后台线程只写进度快照，此处主线程读取）。"""
        try:
            from app import lt_integration as lti
            p = lti.get_download_progress()
        except Exception:
            return
        stage = str(p.get('stage') or '')
        done = int(p.get('done') or 0)
        total = int(p.get('total') or 0)
        if stage not in ('downloading', 'extracting', 'starting'):
            self._hide_lt_download_progress()
            return
        self._lt_progress_active = True
        self.lt_progress_label.setVisible(True)
        self.lt_progress_bar.setVisible(True)
        if stage == 'downloading' and total > 0:
            pct = max(0, min(100, int(done * 100 / total)))
            self.lt_progress_bar.setRange(0, 100)
            self.lt_progress_bar.setValue(pct)
            self.lt_progress_bar.setFormat(f'{pct}%')
        elif stage == 'extracting':
            self.lt_progress_bar.setRange(0, 0)
            self.lt_progress_bar.setFormat(self.lang_mgr.t(
                'status_bar', 'lt_extracting', default='解包…'))
        else:
            self.lt_progress_bar.setRange(0, 0)
            self.lt_progress_bar.setFormat(self.lang_mgr.t(
                'status_bar', 'lt_preparing', default='准备中…'))
        label_text = (self.lang_mgr.t('status_bar', 'lt_downloading',
                                      default='LanguageTool 下载中')
                      if stage != 'extracting'
                      else self.lang_mgr.t('status_bar', 'lt_installing', default='LanguageTool 解包中'))
        self.lt_progress_label.setText(label_text)

    def _hide_lt_download_progress(self):
        """隐藏并复位状态栏下载进度条（完成后自动消失）。"""
        if not self._lt_progress_active:
            return
        self._lt_progress_active = False
        self._lt_progress_timer.stop()
        self.lt_progress_label.setVisible(False)
        self.lt_progress_bar.setVisible(False)
        self.lt_progress_bar.setRange(0, 100)
        self.lt_progress_bar.setValue(0)

    def start_lt_download_progress(self):
        """开始（或复用）状态栏进度显示；由设置页/编辑器在发起下载时调用。"""
        logging.info("状态栏 LanguageTool 进度条启动")
        self._lt_progress_active = True
        self.lt_progress_label.setVisible(True)
        self.lt_progress_bar.setVisible(True)
        self.lt_progress_bar.setRange(0, 0)
        self.lt_progress_bar.setFormat(self.lang_mgr.t(
            'status_bar', 'lt_preparing', default='准备中…'))
        self.lt_progress_label.setText(self.lang_mgr.t(
            'status_bar', 'lt_downloading', default='LanguageTool 下载中'))
        self._lt_progress_timer.start()

    def update_version_info(self):
        """更新版本信息"""
        # 版本文件位于 src/data/version.txt，按 main.py 所在目录解析绝对路径，
        # 避免依赖启动时的当前工作目录（否则打包/换目录启动时找不到）。
        # 注意：本模块已移入 src/app/ 包，__file__ 位于 src/app 下，需上溯一级到 src
        main_py_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # src目录
        version_file_path = os.path.join(main_py_dir, 'data', 'version.txt')
        version = "UNKNOWN"

        if os.path.exists(version_file_path):
            try:
                with open(version_file_path, 'r', encoding='utf-8') as f:
                    version = f.read().strip()
            except Exception:
                version = "ERROR"

        logging.debug("版本信息: %s", version)
        self.version_label.setText(f"VERSION {version}")

    def update_system_resources(self):
        """更新系统资源使用情况（尽量非阻塞，减少 UI 更新）。"""
        import psutil  # 懒加载以加快启动
        # 获取内存使用情况
        memory = psutil.virtual_memory()
        total_memory = memory.total / (1024 ** 2)  # MB
        used_memory = memory.used / (1024 ** 2)  # MB

        # 获取CPU使用率（非阻塞）
        try:
            cpu_percent = psutil.cpu_percent(interval=None)
        except Exception:
            cpu_percent = 0.0

        # 只在显示内容变化时更新 UI，减少重绘
        ram_cpu_text = f"RAM {used_memory:.0f}MB/{total_memory:.0f}MB | CPU {cpu_percent:.0f}%"
        if getattr(self, '_last_ram_cpu_text', None) != ram_cpu_text:
            self.ram_cpu_label.setText(ram_cpu_text)
            self._last_ram_cpu_text = ram_cpu_text

    def start_system_monitoring(self):
        """启动系统监控定时器（间隔可通过配置修改，默认为2000ms）。"""
        import psutil  # 懒加载以加快启动
        # 预热 CPU 采样，避免首次读取阻塞或不准确
        try:
            psutil.cpu_percent(interval=None)
        except Exception:
            pass

        self.system_monitor_timer = QTimer(self)
        self.system_monitor_timer.timeout.connect(self.update_system_resources)
        interval_ms = config_manager.get("system_monitor_interval_ms", 2000)
        try:
            interval_ms = int(interval_ms)
        except Exception:
            interval_ms = 2000
        self.system_monitor_timer.start(interval_ms)
        logging.info(f"启动系统监控定时器 (interval={interval_ms}ms)")

    def stop_system_monitoring(self):
        """停止系统监控定时器"""
        if self.system_monitor_timer:
            self.system_monitor_timer.stop()
            logging.info("停止系统监控定时器")

    def registerFileAssociations(self):
        """注册文件关联"""
        reply = QMessageBox.question(
            self, self.lang_mgr.t('messages', 'confirm_register_assoc_title', default='确认注册'),
            self.lang_mgr.t('messages', 'confirm_register_assoc'),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )

        if reply == QMessageBox.StandardButton.Yes:
            success = system_integration.register_file_associations()
            if success:
                QMessageBox.information(self, self.lang_mgr.t('messages', 'success', default='成功'), self.lang_mgr.t('messages', 'register_assoc_success'))
            else:
                QMessageBox.critical(self, self.lang_mgr.t('messages', 'failed', default='失败'), self.lang_mgr.t('messages', 'register_assoc_failed'))

    def unregisterFileAssociations(self):
        """注销文件关联"""
        reply = QMessageBox.question(
            self, self.lang_mgr.t('messages', 'confirm_unregister_assoc_title', default='确认注销'),
            self.lang_mgr.t('messages', 'confirm_unregister_assoc'),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        logging.info("注销文件关联")

        if reply == QMessageBox.StandardButton.Yes:
            success = system_integration.unregister_file_associations()
            if success:
                QMessageBox.information(self, self.lang_mgr.t('messages', 'success', default='成功'), self.lang_mgr.t('messages', 'unregister_assoc_success'))
                logging.info("成功")
            else:
                QMessageBox.critical(self, self.lang_mgr.t('messages', 'failed', default='失败'), self.lang_mgr.t('messages', 'unregister_assoc_failed'))
                logging.error(f"错误:{self.lang_mgr.t('messages', 'unregister_assoc_failed')}")



    def clearLogs(self):
        """清理日志文件（关闭日志处理器 → 删除日志文件 → 重建处理器）"""
        # 日志目录在 src/log（由 main.py 初始化）；本模块在 src/app/ 下需上溯一级
        log_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'log')
        logging.info("用户触发日志清理，日志目录: %s", log_dir)

        if not os.path.isdir(log_dir):
            QMessageBox.information(
                self,
                self.lang_mgr.t('messages', 'info', default='提示'),
                self.lang_mgr.t('messages', 'clear_logs_none', default='没有找到日志文件，无需清理。')
            )
            logging.info("未找到日志目录，跳过日志清理")
            return

        reply = QMessageBox.question(
            self,
            self.lang_mgr.t('messages', 'confirm_clear_logs_title', default='确认清理'),
            self.lang_mgr.t('messages', 'confirm_clear_logs', default='确定要清理所有日志文件吗？\n清理后，当前日志内容将无法恢复。'),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        if reply != QMessageBox.StandardButton.Yes:
            logging.info("用户取消日志清理")
            return

        removed, errors = clear_log_files(log_dir)
        logging.info("日志清理完成，删除 %d 个文件: %s", len(removed), removed)
        for err in errors:
            logging.error("日志清理错误: %s", err)

        if errors:
            err_text = '; '.join(errors)
            QMessageBox.warning(
                self,
                self.lang_mgr.t('messages', 'warning', default='警告'),
                self.lang_mgr.t('messages', 'clear_logs_failed', error=err_text, default=f'部分日志文件清理失败：{err_text}')
            )
        else:
            QMessageBox.information(
                self,
                self.lang_mgr.t('messages', 'success', default='成功'),
                self.lang_mgr.t('messages', 'clear_logs_success', count=len(removed), default=f'日志清理完成，共删除 {len(removed)} 个文件。')
            )



    def _open_file_path(self, file_path:str, warn_on_failure:bool=False):
        """在【新标签页】中打开指定文件：后台加载并按扩展名自动选预览引擎，成功后更新标签标题/标题栏/最近文件。

        每次打开都会新开一个标签页，因此可同时打开多个文件。
        """
        # 预判：若已在某个标签打开同一文件，直接切到该标签而不重复打开
        # Windows 路径大小写不敏感，统一用 os.path.normcase 比较，避免同一文件
        # 因盘符/大小写差异被重复打开成两个标签。
        target = os.path.normcase(os.path.abspath(file_path))
        for i in range(self.tabs.count()):
            pg = self.tabs.widget(i)
            ed = getattr(pg, 'source', None)
            if ed is None:
                continue
            open_path = getattr(ed, 'current_file_path', '') or ''
            if open_path and os.path.normcase(os.path.abspath(open_path)) == target:
                self.tabs.setCurrentIndex(i)
                return

        # 建立专属于本文件的新页（输入框 + 预览），确保切标签后内容互不干扰
        page, editor = self._make_page()
        idx = self.tabs.addTab(page, os.path.basename(file_path))
        self._refresh_central_view(show_welcome=False)
        self.tabs.setCurrentIndex(idx)
        self._activate_page(page)

        # 用局部变量而非 self.current_file_path：后台加载期间用户可能又打开了
        # 别的文件，self.current_file_path 会被改写（旧实现会把错误的路径写进
        # editor.current_file_path，导致保存到错误的文件）。
        abs_path = os.path.abspath(file_path)
        self.current_file_path = abs_path
        editor.current_file_path = abs_path

        def _load():
            return editor.load_file_with_highlighting(file_path)

        def _on_done(result):
            # 标签可能已在加载期间被用户关闭，此时 page/editor 已销毁
            try:
                if self.tabs.indexOf(page) < 0:
                    logging.info("加载完成但标签已被关闭，忽略: %s", file_path)
                    return
                editor.current_file_path = abs_path
            except RuntimeError:
                # 底层 C++ 对象已删除
                logging.info("加载完成但编辑器已销毁，忽略: %s", file_path)
                return
            if result:
                file_ext = os.path.splitext(file_path)[1].lstrip('.').lower()
                # 更新所属标签标题与窗口标题
                tab_i = self.tabs.indexOf(page)
                if tab_i >= 0:
                    self.tabs.setTabText(tab_i, os.path.basename(file_path))
                # 窗口标题只在「该页仍是当前页」时改写，避免覆盖后打开文件的标题
                if self.tabs.currentWidget() is page:
                    self.setWindowTitle(f"{self.lang_mgr.t('app', 'window_title', default='云墨笔记')} - {file_path}")
                    self.status_label.setText(self.lang_mgr.t('status_bar', 'opened', path=file_path, default=f'已打开: {file_path}'))
                    self.format_label.setText(f"{self.lang_mgr.t('status_bar', 'format')}: {file_ext}")
                    # 当前标签是它，预览按格式选引擎
                    try:
                        page.preview_panel.set_format(file_ext)
                    except Exception:
                        logging.exception('设置预览格式失败: %s', file_ext)
                config_manager.update_recent_files(file_path)
                #  刷新「最近打开」菜单，让新打开的文件立即出现在列表里
                self.updateRecentFilesMenu()
                logging.info(f"文件已加载: {file_path} @ tab")
            else:
                logging.warning(f"加载文件失败或被取消: {file_path}")
                if warn_on_failure:
                    QMessageBox.warning(self, self.lang_mgr.t('messages', 'warning', default='警告'),
                                        self.lang_mgr.t('messages', 'file_load_failed', default='加载文件失败'))

        file_ext = os.path.splitext(file_path)[1].lstrip('.').lower()
        if file_ext in ('html', 'htm'):
            # HTML 走同步加载：load_file_with_highlighting 内部会直接
            # _apply_loaded_content（主线程同步完成），因此这里必须先 load 再回调，
            # 原实现在 load 之前就注册了后台回调，属于顺序错误。
            try:
                result = _load()
            except Exception as e:
                logging.exception('同步加载 HTML 文件失败，退回到后台加载: %s', e)
                run_in_background(_load, on_done=_on_done, on_error=lambda e: QMessageBox.critical(self, self.lang_mgr.t('messages', 'error', default='错误'), str(e)))
            else:
                _on_done(result)
        else:
            run_in_background(_load, on_done=_on_done, on_error=lambda e: QMessageBox.critical(self, self.lang_mgr.t('messages', 'error', default='错误'), str(e)))

    def openSpecificFile(self, file_path:str):
        """打开指定的文件（新标签）。"""
        self._open_file_path(file_path)

    def toggle_preview(self, checked):
        """工具栏“预览”开关：显示/隐藏当前标签页的实时预览面板。"""
        if getattr(self, 'preview_btn', None) is not None:
            self.preview_btn.blockSignals(True)
            self.preview_btn.setChecked(bool(checked))
            self.preview_btn.blockSignals(False)
        page = self.tabs.currentWidget() if self.tabs.count() else None
        if page is None:
            return
        if hasattr(page, 'toggle_preview'):
            page.toggle_preview(checked)
        else:
            # 兼容旧结构（无 EditorTabPage 时的面板）
            self.preview_panel.setVisible(bool(checked))

    def newFile(self):
        """新建文件：另开一个新标签页（不再复用当前编辑器）。"""
        msg_new = self.lang_mgr.t('titles', 'new_file', default='+')
        editor = self._add_new_document_tab(msg_new=msg_new)
        self.setWindowTitle(f"{self.lang_mgr.t('app','window_title', default='云墨笔记')} - {msg_new}")
        self.status_label.setText(self.lang_mgr.t('status_bar','new', default='新建文件'))
        self.format_label.setText(f"{self.lang_mgr.t('status_bar','format')}: {self.lang_mgr.t('formats','text', default='文本')}")
        if editor is not None:
            editor.current_file_path = ''
            editor.set_syntax_highlighting_for_format('text')
        logging.info("用户选择新建文件（新标签）")

    def openFile(self):
        """打开文件（弹出文件选择对话框）。"""
        file_path, _ = QFileDialog.getOpenFileName(
            self, self.lang_mgr.t('dialogs', 'open_file'), '',
            self._getFileFilters()
        )
        logging.info(f"用户选择打开文件路径: {file_path}")
        if not file_path:
            return
        self._open_file_path(file_path, warn_on_failure=True)

    def _update_active_tab_title(self, editor):
        """以当前编辑器的文件名刷新其标签标题。

        用标签页自身的索引（而非 currentIndex）定位，避免向「刚保存完但已被
        切走」的标签写错标题。
        """
        if editor is None:
            return
        page = getattr(self, '_page_widget', None)
        i = self.tabs.indexOf(page) if page is not None else -1
        if i < 0:
            i = self.tabs.currentIndex()
        if i < 0:
            return
        # 只使用编辑器自己的路径，不回退到全局 current_file_path（可能是别的文档）
        path = getattr(editor, 'current_file_path', '') or ''
        title = os.path.basename(path) if path else self.tabs.tabText(i)
        self.tabs.setTabText(i, title)

    def saveFile(self):
        """保存文件（后台保存以避免阻塞）。作用于当前标签页的编辑器。"""
        editor = self.get_current_editor()
        if editor is None:
            return
        # 只信任「当前编辑器自己的」路径：原实现回退到 self.current_file_path，
        # 会让一个未命名的新标签（current_file_path 为空）把上一个文档的路径
        # 当成自己的路径，从而静默覆盖另一个文件。
        path = getattr(editor, 'current_file_path', '') or ''
        if not path:
            logging.debug("当前无文件路径，转入另存为")
            self.saveAsFile()
            return

        self.current_file_path = path

        # 主线程先捕获文档状态（toPlainText/isModified 等 GUI 访问），后台仅做文件 I/O
        try:
            state = editor._capture_save_state()
        except Exception as e:
            QMessageBox.critical(self, self.lang_mgr.t('messages', 'error', default='错误'), str(e))
            return

        def _save():
            return editor._write_save_state(path, state)

        def _on_done(wrote_doc):
            try:
                editor._finalize_save(wrote_doc)
            except Exception:
                logging.exception('保存后更新文档状态失败')
            self.status_label.setText(self.lang_mgr.t('status_bar', 'saved', path=path))
            self._update_active_tab_title(editor)
            self._update_window_title_from_state()
            logging.info(f"文件已保存: {path}")

        run_in_background(_save, on_done=_on_done, on_error=lambda e: QMessageBox.critical(self, self.lang_mgr.t('messages','error', default='错误'), str(e)))

    def saveAsFile(self):
        """另存为文件（后台保存以避免阻塞）。"""
        editor = self.get_current_editor()
        if editor is None:
            logging.warning("另存为中止：当前没有可用的编辑器")
            return
        file_path, _ = QFileDialog.getSaveFileName(
            self, self.lang_mgr.t('dialogs', 'save_file'), '',
            self._getFileFilters()
        )
        logging.info(f"用户选择另存为路径: {file_path}")
        if not file_path:
            return

        # 主线程先捕获文档状态，后台仅做文件 I/O
        try:
            state = editor._capture_save_state()
        except Exception as e:
            QMessageBox.critical(self, self.lang_mgr.t('messages', 'error', default='错误'), str(e))
            return

        def _save():
            return editor._write_save_state(file_path, state)

        def _on_done(wrote_doc):
            try:
                editor._finalize_save(wrote_doc)
            except Exception:
                logging.exception('保存后更新文档状态失败')
            editor.current_file_path = file_path
            self.current_file_path = file_path
            file_ext = os.path.splitext(file_path)[1].lstrip('.').lower()
            self._update_active_tab_title(editor)
            self._update_window_title_from_state()
            self.status_label.setText(self.lang_mgr.t('status_bar', 'saved', path=file_path))
            self.format_label.setText(f"{self.lang_mgr.t('status_bar', 'format')}: {file_ext}")
            # 用承载该编辑器的页（而非 currentWidget，它可能是别的标签），
            # 另存为后让这个页的预览按新扩展名自动选引擎
            page = getattr(editor, 'parent', lambda: None)()
            while page is not None and not hasattr(page, 'preview_panel'):
                page = page.parent()
            panel = getattr(page, 'preview_panel', None)
            if panel is not None:
                try:
                    panel.set_format(file_ext)
                except Exception:
                    logging.exception('设置预览格式失败: %s', file_ext)
            config_manager.update_recent_files(file_path)
            self.updateRecentFilesMenu()
            logging.info(f"文件已保存: {file_path}")

        run_in_background(_save, on_done=_on_done, on_error=lambda e: QMessageBox.critical(self, self.lang_mgr.t('messages','error', default='错误'), str(e)))

    def updateRecentFilesMenu(self, menu=None):
        """更新最近打开的文件菜单。

        菜单没有条目时禁用（而非留一个空菜单）；每次打开/保存文件后应重新调用，
        否则「最近打开」列表会一直停留在启动那一刻的状态。
        """
        menu = menu if menu is not None else getattr(self, '_recent_menu', None)
        if menu is None:
            return
        menu.clear()
        recent_files = config_manager.get_recent_files()

        for file_path in recent_files:
            action = QAction(file_path, self)
            action.triggered.connect(lambda checked, fp=file_path: self.loadRecentFile(fp))
            menu.addAction(action)
        menu.setEnabled(bool(recent_files))

    def loadRecentFile(self, file_path:str):
        """加载最近打开的文件。"""
        if not os.path.exists(file_path):
            QMessageBox.warning(self, self.lang_mgr.t('messages','error', default='错误'), self.lang_mgr.t('messages','file_not_exist', path=file_path, default=f'文件不存在: {file_path}'))
            logging.warning(f"尝试加载不存在的文件: {file_path}")
            recent_files = config_manager.get_recent_files()
            if file_path in recent_files:
                recent_files.remove(file_path)
                config_manager.set("recent_files", recent_files)
            return
        self._open_file_path(file_path)

    def findText(self):
        """查找文本"""
        logging.debug("打开查找对话框")
        # 用当前活动标签的编辑器（self.text_edit 在切换标签后可能已过期）
        editor = self.get_current_editor()
        if editor is None:
            logging.warning("查找中止：当前没有可用的编辑器")
            return
        find_dialog = FindReplaceDialog(self, editor)
        # 非模态显示：必须保留引用，否则对话框会被 Python 立即回收而一闪即逝
        self._find_dialog = find_dialog
        find_dialog.show()
        find_dialog.raise_()
        find_dialog.activateWindow()

    def replaceText(self):
        """替换文本"""
        logging.debug("打开替换对话框")
        editor = self.get_current_editor()
        if editor is None:
            logging.warning("替换中止：当前没有可用的编辑器")
            return
        find_dialog = FindReplaceDialog(self, editor, replace_mode=True)
        self._find_dialog = find_dialog
        find_dialog.show()
        find_dialog.raise_()
        find_dialog.activateWindow()

    def setFont(self):
        """设置字体"""
        font, ok = QFontDialog.getFont(self.text_edit.font(), self, self.lang_mgr.t('dialogs','select_font', default='选择字体'))
        if ok:
            self.text_edit.setFont(font)
            # 保存字体设置到配置
            config_manager.set("font_family", font.family())
            config_manager.set("font_size", font.pointSize())
            logging.info(f"用户设置字体: {font.family()} {font.pointSize()}pt")

    def performSyntaxCheck(self):
        """执行语法检查（后台线程执行，避免大文件阻塞 UI；结果在主线程弹出）。

        结果异步送达（见 _on_syntax_check_done）；空文档等少数情况同步返回结果。
        """
        # 主线程安全读取内容与格式快照，纯计算交给后台线程
        try:
            content = self.text_edit.toPlainText()
            fmt = self.text_edit.get_current_file_format()
        except Exception as e:
            QMessageBox.critical(self, self.lang_mgr.t('messages','error', default='错误'), str(e))
            logging.exception("读取文档内容用于语法检查时发生异常")
            return False, [str(e)]

        # 空前缀（新建/清空文档）无须跑语法检查，避免误报“Expecting value”等解析错误
        if not content.strip():
            _conf = self.lang_mgr.t('messages', 'syntax_check_passed', default='语法检查通过！')
            QMessageBox.information(
                self,
                self.lang_mgr.t('messages', 'syntax_check', default='语法检查'),
                f"{fmt.upper()} {_conf}（空文档）",
            )
            self.on_syntax_check_result(True, [])
            return True, []

        def _check():
            try:
                checker = SyntaxChecker()
                return checker.check_syntax_by_format(fmt, content)
            except Exception as e:
                logging.exception("语法检查执行时发生异常")
                return False, [str(e)]

        # 后台执行，避免阻塞 UI；on_done 经主线程回调。结果异步送达，此处不再
        # 同步返回 (True, [])，避免把尚未完成的检查误报为成功。
        run_in_background(_check, on_done=lambda res: self._on_syntax_check_done(res, fmt))
        return None

    def _on_syntax_check_done(self, res, fmt=''):
        """语法检查主线程回调：弹出结果并更新状态栏。fmt 为检查发起时的格式，
        避免异步期间用户切换标签后取到别的文档格式。"""
        is_valid = True
        messages = []
        if isinstance(res, tuple) and len(res) == 2:
            is_valid, messages = res
        elif isinstance(res, Exception):
            is_valid, messages = False, [str(res)]

        logging.info(f"语法检查结果: is_valid={is_valid}, messages_count={len(messages) if messages else 0}")
        self.on_syntax_check_result(is_valid, messages)

        if is_valid and not messages:
            # 语法通过提示
            msg = f"{fmt.upper()} {self.lang_mgr.t('messages','syntax_check_passed', default='语法检查通过！')}"
            QMessageBox.information(self, self.lang_mgr.t('messages','syntax_check', default='语法检查'), msg)
        elif is_valid and messages:
            # 仅有警告，显示详细信息
            msg_box = QMessageBox(self)
            msg_box.setIcon(QMessageBox.Icon.Information)
            msg_box.setWindowTitle(self.lang_mgr.t('messages','syntax_check', default='语法检查'))
            msg_box.setText(f"{fmt.upper()} {self.lang_mgr.t('messages','syntax_check_completed_warnings', default='语法检查完成，发现一些警告：')}")
            msg_box.setDetailedText('\n'.join(messages))
            msg_box.exec()
        else:
            # 存在错误，使用警告图标并显示详细信息
            msg_box = QMessageBox(self)
            msg_box.setIcon(QMessageBox.Icon.Warning)
            msg_box.setWindowTitle(self.lang_mgr.t('messages','syntax_check', default='语法检查'))
            msg_box.setText(f"{fmt.upper()} {self.lang_mgr.t('messages','syntax_check_found_issues', default='语法检查发现问题：')}")
            msg_box.setDetailedText('\n'.join(messages))
            msg_box.exec()
            logging.info("语法检查发现问题: " + '\n'.join(messages))

    def on_syntax_check_result(self, is_valid:bool, messages:list):
        """语法检查结果回调"""
        # 可以在这里处理语法检查结果，比如在状态栏显示提示
        logging.debug("语法检查结果回调: is_valid=%s, messages_count=%d", is_valid, len(messages) if messages else 0)
        if is_valid and not messages:
            self.status_label.setText(self.lang_mgr.t('status_bar','syntax_ok', default='语法检查: 通过'))
        elif is_valid and messages:
            self.status_label.setText(self.lang_mgr.t('status_bar','syntax_warning', default='语法检查: 警告'))
        else:
            self.status_label.setText(self.lang_mgr.t('status_bar','syntax_error', default='语法检查: 发现错误'))       #傻*学校，提前开学的是GAY!!!!!!!!!!


    def updateCursorPosition(self):
        """更新光标位置显示"""
        cursor = self.text_edit.textCursor()
        line = cursor.blockNumber() + 1
        col = cursor.columnNumber() + 1
        self.cursor_pos_label.setText(self.lang_mgr.t('status_bar','line_col', line=line, col=col))

    def loadPlugin(self):
        """加载插件（复制到插件目录；Node.js 插件随后可经「执行插件」启动）。"""
        plugin_path, _ = QFileDialog.getOpenFileName(
            self, self.lang_mgr.t('dialogs', 'select_plugin', default='选择插件'), 'plugins/',
            self._getPluginFilters()
        )
        logging.info(f"用户选择加载插件: {plugin_path}")

        if not plugin_path:
            return

        plugin_filename = os.path.basename(plugin_path)
        if not plugin_manager.is_supported_plugin(plugin_path):
            ext = os.path.splitext(plugin_filename)[1]
            QMessageBox.warning(
                self, self.lang_mgr.t('messages', 'warning', default='警告'),
                self.lang_mgr.t('messages', 'plugin_unsupported_type', ext=ext,
                                default=f'不支持的插件类型：{ext}'))
            return

        def _copy():
            # 使用绝对插件目录（不依赖 CWD，与 plugin_manager.PLUGINS_DIR 一致）
            os.makedirs(plugin_manager.PLUGINS_DIR, exist_ok=True)
            dest = os.path.join(plugin_manager.PLUGINS_DIR, plugin_filename)
            shutil.copy2(plugin_path, dest)
            # 复制成功即记录到已加载列表（Node 插件还没启动，仅登记）
            if plugin_manager.is_supported_plugin(dest):
                plugin_manager.add_loaded_plugin(plugin_filename)
            return dest

        def _on_done(res):
            if isinstance(res, Exception):
                QMessageBox.critical(self, self.lang_mgr.t('messages', 'error', default='错误'),
                                     self.lang_mgr.t('messages', 'plugin_load_failed', error=str(res),
                                                     default=f'加载插件失败: {str(res)}'))
                return
            if plugin_manager.is_node_plugin(res):
                self.runPluginByName(plugin_filename, quiet_success=True)
            else:
                QMessageBox.information(
                    self, self.lang_mgr.t('messages', 'success', default='成功'),
                    self.lang_mgr.t('messages', 'plugin_loaded', plugin=plugin_filename,
                                    default=f'插件 {plugin_filename} 已加载到插件目录。请使用「执行插件」来运行它。'))

        run_in_background(_copy, on_done=_on_done,
                          on_error=lambda e: QMessageBox.critical(self, self.lang_mgr.t('messages', 'error', default='错误'), str(e)))

    def _running_plugin_host(self, plugin_name):
        """返回正在运行的指定插件的宿主（按插件名匹配），没有则返回 None。"""
        for host in self._node_plugin_hosts:
            try:
                running = host.plugin_name()
            except Exception:
                running = os.path.basename(getattr(host, 'plugin_path', ''))
            if running == plugin_name:
                return host
        return None

    def runPluginByName(self, plugin_name, quiet_success=False):
        """运行指定插件：.js/.mjs 走 QProcess 宿主，.qss 走样式加载。"""
        if not plugin_name:
            return False
        plugin_path = os.path.join(plugin_manager.PLUGINS_DIR, plugin_name)

        if not plugin_manager.is_node_plugin(plugin_path):
            def _exec():
                return plugin_manager.execute_plugin(plugin_path)

            def _on_done(res):
                if isinstance(res, Exception):
                    QMessageBox.critical(self, self.lang_mgr.t('messages', 'plugin_exec_failed_title', default='插件执行失败'), str(res))
                    logging.exception("插件执行异常")
                    return
                if not quiet_success:
                    if res[0]:
                        QMessageBox.information(self, self.lang_mgr.t('messages', 'plugin_exec_success_title', default='插件执行成功'),
                                                self.lang_mgr.t('messages', 'plugin_exec_success_msg', plugin=plugin_name, output=res[1],
                                                                default=f'插件 {plugin_name} 执行成功:\n{res[1]}'))
                    else:
                        QMessageBox.critical(self, self.lang_mgr.t('messages', 'plugin_exec_failed_title', default='插件执行失败'),
                                             self.lang_mgr.t('messages', 'plugin_exec_failed_msg', plugin=plugin_name, output=res[1],
                                                             default=f'插件 {plugin_name} 执行失败:\n{res[1]}'))

            run_in_background(_exec, on_done=_on_done,
                              on_error=lambda e: QMessageBox.critical(self, self.lang_mgr.t('messages', 'error', default='错误'), str(e)))
            return True

        if self._running_plugin_host(plugin_name) is not None:
            self.show_status_message(
                self.lang_mgr.t('messages', 'plugin_running', plugin=plugin_name,
                                default=f'插件 {plugin_name} 已在运行中'), 3000)
            return True

        # Node.js 插件：必须在 Qt 主线程启动（QProcess + 控件创建）
        try:
            from app.node_plugin_host import NodePluginHost
            host = NodePluginHost(self, plugin_path)
            self._node_plugin_hosts.append(host)

            def _on_finish(success, output, started=True):
                # started=False：宿主启动阶段失败（Node 缺失/超时）
                if host in self._node_plugin_hosts:
                    self._node_plugin_hosts.remove(host)
                try:
                    host.remove_widgets()
                except Exception:
                    logging.exception("清理插件控件失败")
                if success:
                    return
                if started:
                    QMessageBox.critical(self, self.lang_mgr.t('messages', 'plugin_exec_failed_title', default='插件执行失败'),
                                         self.lang_mgr.t('messages', 'plugin_exec_failed_msg', plugin=plugin_name, output=output,
                                                         default=f'插件 {plugin_name} 执行失败:\n{output}'))
                else:
                    # 启动阶段失败（Node 缺失/超时）：非阻塞状态栏提示，不回退到弹窗
                    self.show_status_message(
                        self.lang_mgr.t('messages', 'plugin_start_failed', plugin=plugin_name, output=output,
                                        default=f'插件 {plugin_name} 无法启动：{output}'), 5000)

            def _on_started():
                self.show_status_message(
                    self.lang_mgr.t('messages', 'plugin_started', plugin=plugin_name,
                                    default=f'插件 {plugin_name} 已启动'), 3000)

            host.set_on_finish(_on_finish)
            host.set_on_started(_on_started)
            host.start()
            # 确保无文档时也能显示插件面板（否则停在欢迎页看不到控件）
            self._refresh_central_view()
            return True
        except Exception as e:
            logging.exception("启动 Node 插件失败")
            QMessageBox.critical(self, self.lang_mgr.t('messages', 'plugin_exec_failed_title', default='插件执行失败'),
                                 self.lang_mgr.t('messages', 'plugin_exec_failed_msg', plugin=plugin_name, output=str(e),
                                                 default=f'插件 {plugin_name} 执行失败:\n{str(e)}'))
            return False

    def executePlugin(self):
        """执行插件。Node.js 插件通过 QProcess 以 JSON 桥接启动（可添加 GUI 控件）。"""
        available_plugins = plugin_manager.get_available_plugins()

        if not available_plugins:
            QMessageBox.information(self, self.lang_mgr.t('messages', 'info', default='提示'),
                                    self.lang_mgr.t('messages', 'no_plugins', default='没有找到可用的插件'))
            return

        plugin_name, ok = QInputDialog.getItem(
            self, self.lang_mgr.t('dialogs', 'execute_plugin', default='执行插件'),
            self.lang_mgr.t('dialogs', 'select_plugin_to_run', default='选择要执行的插件:'),
            available_plugins, 0, False
        )
        logging.info(f"用户选择执行插件: {plugin_name}, 确认: {ok}")

        if not (ok and plugin_name):
            return
        self.runPluginByName(plugin_name)

    def stopActivePlugins(self):
        """停止所有正在运行的 Node.js 插件。"""
        for host in list(self._node_plugin_hosts):
            try:
                host.stop()
            except Exception:
                logging.exception("停止插件失败")
            try:
                host.remove_widgets()
            except Exception:
                logging.exception("清理插件控件失败")
        self._node_plugin_hosts.clear()

    # ---- NodePluginHost 控制器接口 --------------------------------------
    def _plugin_editor(self):
        """当前活动编辑器（优先活动标签页，退化到兜底编辑器）。

        不用 self.text_edit：未打开文档时它指向未挂载到标签页的兜底编辑器，
        或标签关闭后可能成为已销毁对象——插件读写会静默失效/抛 RuntimeError。
        """
        ed = self.get_current_editor()
        if ed is None:
            ed = getattr(self, 'text_edit', None)
        # 已销毁的 C++ 对象
        if ed is not None:
            try:
                ed.toPlainText()
            except (RuntimeError, AttributeError):
                return None
        return ed

    def get_editor_text(self):
        ed = self._plugin_editor()
        if ed:
            try:
                return ed.toPlainText()
            except Exception:
                return ''
        return ''

    def set_editor_text(self, text:str):
        ed = self._plugin_editor()
        if ed:
            ed.setPlainText(text)

    def get_selected_text(self):
        ed = self._plugin_editor()
        if ed:
            try:
                return ed.textCursor().selectedText()
            except Exception:
                return ''
        return ''

    def replace_selected_text(self, text:str):
        ed = self._plugin_editor()
        if ed:
            cursor = ed.textCursor()
            if cursor.hasSelection():
                cursor.insertText(text)
                ed.setTextCursor(cursor)

    def insert_text(self, text:str):
        ed = self._plugin_editor()
        if ed:
            cursor = ed.textCursor()
            cursor.insertText(text)
            ed.setTextCursor(cursor)

    def get_editor_path(self):
        ed = self._plugin_editor()
        path = getattr(ed, 'current_file_path', '') if ed is not None else ''
        return path or getattr(self, 'current_file_path', '') or ''

    def add_plugin_widget(self, widget, index=None):
        """把 Node 插件创建的控件放进插件面板布局。

        index 为 None 时追加到末尾；否则插入到指定下标（不含末尾伸缩项）。
        """
        if self.plugin_panel_container is None:
            return
        # 只在不可见时才切换（面板已可见时 setVisible(True) 会重置分栏宽度，
        # 平台或用户调整过的宽度会被恢复到默认 320，配合插件每次添加控件尤其明显）。
        if not self.plugin_panel_container.isVisible():
            self._set_plugin_panel_visible(True)
        # 去掉末尾的伸缩，把控件加到其前
        items = self.plugin_panel_layout.count()
        last = self.plugin_panel_layout.itemAt(items - 1) if items else None
        if last is not None and last.spacerItem() is not None:
            self.plugin_panel_layout.removeItem(last)
        if index is not None:
            try:
                idx = max(0, min(int(index), self.plugin_panel_layout.count()))
                self.plugin_panel_layout.insertWidget(idx, widget)
            except Exception:
                self.plugin_panel_layout.addWidget(widget)
        else:
            self.plugin_panel_layout.addWidget(widget)
        self.plugin_panel_layout.addStretch(1)

    def _set_plugin_panel_visible(self, visible):
        """显示/隐藏插件面板，并同步调整分栏尺寸。"""
        if getattr(self, 'plugin_panel_container', None) is None:
            return
        self.plugin_panel_container.setVisible(visible)
        sizes = self.workspace.sizes()
        if visible:
            if len(sizes) == 2 and sizes[1] == 0:
                total = sum(sizes) or 1200
                self.workspace.setSizes([max(1, total - 320), 320])
            self.workspace.setStretchFactor(1, 1)
        else:
            if len(sizes) == 2 and sizes[1] != 0:
                self.workspace.setSizes([sum(sizes), 0])
        # 无标签时切换欢迎页/工作区：插件面板可见则必须显示工作区
        try:
            self._refresh_central_view()
        except Exception:
            pass

    def _ensure_plugin_panel_visible(self):
        """确保插件面板可见（控件加入时调用）。"""
        if getattr(self, 'plugin_panel_container', None) is None:
            return
        if not self.plugin_panel_container.isVisible():
            self._set_plugin_panel_visible(True)

    def togglePluginPanel(self):
        """显示/隐藏插件面板。"""
        if getattr(self, 'plugin_panel_container', None) is None:
            return
        self._set_plugin_panel_visible(not self.plugin_panel_container.isVisible())

    def openPluginFolder(self):
        """在文件管理器中打开插件目录。"""
        try:
            os.makedirs(plugin_manager.PLUGINS_DIR, exist_ok=True)
            from PySide6.QtGui import QDesktopServices
            from PySide6.QtCore import QUrl
            ok = QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.abspath(plugin_manager.PLUGINS_DIR)))
            if not ok:
                self.show_status_message(
                    self.lang_mgr.t('messages', 'plugin_open_dir_failed',
                                    default='无法打开插件目录'), 3000)
            return ok
        except Exception:
            logging.exception("打开插件目录失败")
            self.show_status_message(
                self.lang_mgr.t('messages', 'plugin_open_dir_failed',
                                default='无法打开插件目录'), 3000)
            return False

    def clear_plugin_panel(self):
        """清空插件面板中的所有控件。"""
        if getattr(self, 'plugin_panel_layout', None) is None:
            return
        while self.plugin_panel_layout.count():
            item = self.plugin_panel_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        self.plugin_panel_layout.addStretch(1)
        if getattr(self, 'plugin_panel_container', None):
            self.plugin_panel_container.setVisible(False)

    def get_parent_widget(self):
        """供 Node 插件宿主作为消息框等弹窗的父窗口。"""
        return self

    def get_cursor_position(self):
        """返回 (block, column)，块序从 0 开始。"""
        ed = self._plugin_editor()
        if not ed:
            return 0, 0
        c = ed.textCursor()
        return c.blockNumber(), c.positionInBlock()

    def set_cursor_position(self, block, column):
        """将光标移动到指定的 (block, column)。"""
        ed = self._plugin_editor()
        if not ed:
            return
        c = ed.textCursor()
        doc = ed.document()
        if block < 0 or block >= doc.blockCount():
            return
        target = doc.findBlockByNumber(block)
        block_len = len(target.text())
        col = max(0, min(int(column), block_len))
        c.setPosition(target.position() + col)
        ed.setTextCursor(c)

    def get_block_count(self):
        ed = self._plugin_editor()
        return ed.document().blockCount() if ed else 0

    def get_line_text(self, line):
        ed = self._plugin_editor()
        if not ed:
            return ''
        doc = ed.document()
        if line < 0 or line >= doc.blockCount():
            return ''
        return doc.findBlockByNumber(int(line)).text()

    # ---- 编辑器增强（供插件桥调用） --------------------------------------
    def set_selection(self, start, end):
        """把 [start, end) 设为选区。"""
        ed = self._plugin_editor()
        if not ed:
            return
        cursor = ed.textCursor()
        cursor.setPosition(max(0, int(start)))
        cursor.setPosition(max(0, int(end)), QTextCursor.MoveMode.KeepAnchor)
        ed.setTextCursor(cursor)

    def get_selection(self):
        """返回 (start, end, text)。"""
        ed = self._plugin_editor()
        if not ed:
            return 0, 0, ''
        cursor = ed.textCursor()
        start = cursor.selectionStart()
        end = cursor.selectionEnd()
        return start, end, cursor.selectedText()

    def insert_text_at(self, position:int, text:str):
        """在指定文档位置插入文本。"""
        ed = self._plugin_editor()
        if not ed:
            return
        cursor = ed.textCursor()
        cursor.setPosition(int(position))
        cursor.insertText(str(text))
        ed.setTextCursor(cursor)

    def get_character_count(self):
        ed = self._plugin_editor()
        if not ed:
            return 0
        return len(ed.toPlainText())

    def get_document_modified(self):
        ed = self._plugin_editor()
        if not ed:
            return False
        return ed.document().isModified()

    def set_document_modified(self, modified:bool):
        ed = self._plugin_editor()
        if not ed:
            return False
        ed.document().setModified(bool(modified))
        return True

    def get_current_file_format(self):
        try:
            return self.text_edit.get_current_file_format()
        except Exception:
            return ''

    def show_status_message(self, text:str, timeout:int=0):
        """在状态栏显示临时消息。"""
        if not hasattr(self, 'status_bar') or self.status_bar is None:
            return
        self.status_bar.showMessage(str(text), int(timeout))

    def managePlugins(self):
        """管理插件"""
        logging.info("打开插件管理对话框")
        dialog = PluginManagementDialog(self)
        dialog.exec()
        dialog.deleteLater()

    def openPluginManager(self):
        """打开设置页并定位到插件页（设置以标签页形式嵌入主窗口）。"""
        try:
            self._open_settings_page(page='plugin')
        except Exception:
            logging.exception("打开插件设置页失败")
            self.managePlugins()

    def showPluginHelp(self):
        """显示插件帮助"""
        help_text = self.lang_mgr.t('dialogs', 'plugin_help', default="""
云墨笔记插件系统说明：

支持的插件类型：
- Node.js (.js/.mjs) - 需要 Node.js 环境，可添加 GUI 控件、调用外部 Python 库与 Node.js 扩展
- 样式包 (.qss) - Qt 样式

插件目录：当前目录下的 plugins/ 文件夹

安全说明：
- 仅执行您信任的插件
- 插件可能访问您的文件系统和网络
- 建议在执行前检查插件源码

开发说明：
- 使用 JavaScript 编写插件，可访问全局对象 yunmo
- 支持读取/写入编辑器内容、创建控件、调用外部 Python 库
- 需要帮助请前往 README.MD
""")
        QMessageBox.information(self, self.lang_mgr.t('dialogs', 'plugin_help_title', default='插件帮助'), help_text)
        logging.info("显示插件帮助信息")

    def _iter_document_editors(self):
        """产出所有文档标签页的 (index, page, editor)，跳过设置页与非编辑器页。"""
        for i in range(self.tabs.count()):
            page = self.tabs.widget(i)
            editor = getattr(page, 'source', None)
            if editor is not None:
                yield i, page, editor

    def _confirm_save_all(self):
        """退出前逐个询问所有「已修改」的文档；返回 False 表示用户取消退出。

        原实现只检查 self.text_edit（当前标签），其它标签的未保存修改会被静默
        丢弃；并且在异步 saveFile() 之后立即 accept()，保存其实还没落盘。
        """
        for i, page, editor in list(self._iter_document_editors()):
            try:
                modified = editor.document().isModified()
            except Exception:
                continue
            if not modified:
                continue
            title = self.tabs.tabText(i) or editor.current_file_path or '?'
            reply = QMessageBox.question(
                self,
                self.lang_mgr.t('messages', 'confirm', default='确认'),
                f"{title}\n" + self.lang_mgr.t(
                    'messages', 'document_modified_save', default='文档已被修改，是否保存?'),
                QMessageBox.StandardButton.Save
                | QMessageBox.StandardButton.Discard
                | QMessageBox.StandardButton.Cancel,
            )
            if reply == QMessageBox.StandardButton.Cancel:
                logging.info("用户取消退出（标签 %d 未保存）", i)
                return False
            if reply == QMessageBox.StandardButton.Save:
                # 直接在主线程同步保存，确保退出前真的落盘。
                # 只用编辑器自己的路径，避免把别的文档路径当成它的（会覆盖错文件）。
                path = getattr(editor, 'current_file_path', '') or ''
                if not path:
                    file_path, _ = QFileDialog.getSaveFileName(
                        self, self.lang_mgr.t('dialogs', 'save_file'), '',
                        self._getFileFilters())
                    if not file_path:
                        logging.info("用户取消了另存为，终止退出")
                        return False
                    path = file_path
                if not editor.save_file(path):
                    QMessageBox.warning(
                        self, self.lang_mgr.t('messages', 'warning', default='警告'),
                        self.lang_mgr.t('messages', 'file_save_failed', default='保存文件失败'))
                    return False
                editor.current_file_path = path
                logging.info("退出前已保存: %s", path)
        return True

    def closeEvent(self, event:QCloseEvent):
        """关闭事件处理"""
        # 先确认是否可关闭（含未保存更改提示）；用户取消则直接返回，
        # 避免提前停掉监控/插件导致取消后功能停摆。
        logging.info("检查文档是否有未保存的更改")
        if not self._confirm_save_all():
            event.ignore()
            return

        # 确认关闭后，再停止系统监控与正在运行的 Node.js 插件
        self.stop_system_monitoring()
        logging.info("系统监控已停止")
        self.stopActivePlugins()

        # 保存窗口尺寸到配置（放在确认之后，避免用户取消退出时仍写入配置）
        config_manager.set("window_width", self.width())
        config_manager.set("window_height", self.height())      #都看到这了不给个STAR吗
        logging.info(f"窗口尺寸已保存: {self.width()}x{self.height()}")
        event.accept()
