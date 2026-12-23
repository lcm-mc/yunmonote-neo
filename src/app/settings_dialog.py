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

import os
import logging
from PySide6.QtWidgets import *
from PySide6.QtGui import *
from PySide6.QtCore import *

from language_manager import get_language_manager, init_language_manager
from app.config_manager import config_manager
from app import plugin_manager, system_integration


#  ---------------------------------------------------------------------------
#  路径工具：资产（图标/图片）与 qss 主题文件均在 src 目录内解析绝对路径，
#  以便无论从哪个工作目录启动都能找到。
#  ---------------------------------------------------------------------------
def get_src_dir():
    """返回本模块所在的 src 目录（settings_dialog.py 位于 src/app 下，上溯一级）。"""
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def get_asset_path(rel_path):
    """拼接到 src 目录下的资源文件，如 'assets/settings.jpg'。"""
    return os.path.join(get_src_dir(), rel_path)


def get_theme_icon_path():
    """设置窗口入口图标：src/assets/settings.jpg（文件由用户自行放入，可能暂不存在）。"""
    return get_asset_path(os.path.join('assets', 'settings.jpg'))


#  ---------------------------------------------------------------------------
#  主题模型。
#  预设主题存放于 src/qss/*.qss；入口保留一份 "default" 主题，对应于全局
#  src/style.qss（默认外观）。config['theme'] 保存当前主题名。
#  ---------------------------------------------------------------------------
BUILTIN_THEMES = {
    #  主题名(存配置)  ->  (显示名, 对应 .qss 文件名)
    'default': ('默认主题，跟随系统，您也可以通过修改qss目录下的style.qss以自定义此主题', 'style.qss'),
    'dark':    ('深色主题', os.path.join('qss', 'dark.qss')),
    'blue':    ('蓝色主题', os.path.join('qss', 'blue.qss')),
}

THEME_DISPLAY_NAMES = {
    'default': '默认主题，跟随系统，您也可以通过修改qss目录下的style.qss以自定义此主题',
    'dark': '深色主题',
    'blue': '蓝色主题',
}


def get_available_themes():
    """返回 (theme_key, display_name) 列表，仅保留 .qss 文件确实存在的主题。"""
    result = []
    for key, (name, rel_qss) in BUILTIN_THEMES.items():
        path = os.path.join(get_src_dir(), rel_qss)
        if os.path.exists(path):
            result.append((key, name))
    return result


def load_theme_qss(theme_key):
    """读取指定主题的 qss 内容；找不到时返回 None。"""
    info = BUILTIN_THEMES.get(theme_key)
    if not info:            # awa
        return None
    rel = info[1]
    path = os.path.join(get_src_dir(), rel)
    if not os.path.exists(path):
        logging.warning('主题文件不存在: %s', path)
        return None
    try:
        with open(path, 'r', encoding='utf-8') as f:
            return f.read()
    except Exception as e:
        logging.error('读取主题失败 %s: %s', path, e)
        return None


def apply_theme(theme_key):
    """把指定主题应用到整个应用；返回是否成功。主题 'default' 对应全局 style.qss。"""
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance()
    if app is None:
        return False
    qss = load_theme_qss(theme_key) or ''
    try:
        app.setStyleSheet(qss)
        #  主题切换后让内嵌实时预览面板按新配色立即重渲染（低耦合：按属性查找）
        try:
            #  先失效预览配色缓存，否则预览仍会用旧主题的底色/文字色
            from app.preview_window import invalidate_theme_color_cache
            invalidate_theme_color_cache()
        except Exception:
            pass
        try:
            for w in app.topLevelWidgets():
                panel = getattr(w, 'preview_panel', None)
                if panel is not None:
                    try:
                        panel.refresh_current()
                    except Exception:
                        pass
        except Exception:
            pass
        logging.info('已应用主题: %s (%d 字符)', theme_key, len(qss))
        return True
    except Exception as e:
        logging.error('应用主题失败 %s: %s', theme_key, e)
        return False


def current_theme_safe():
    """返回配置中的主题名；若非法则回退到 default。"""
    theme = config_manager.get('theme', 'default')
    if theme not in BUILTIN_THEMES:
        theme = 'default' if 'default' in BUILTIN_THEMES else None
    if theme is None:
        theme = next(iter(BUILTIN_THEMES))
    return theme


#  语言切换时应用会重启，为了复用主窗口内原有的确认流程，交由回调处理。
class SettingsDialog(QDialog):
    """统一切换设置窗口。

    汇集以往分散在菜单栏中的主题、字体、插件、默认打开方式（文件关联）、
    语言、日志维护等到一个窗口。categories 通过左侧导航 + 右侧面板呈现。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.parent_window = parent  #  MainWindow，用于复用其行动作（执行插件等）
        self.lang_mgr = get_language_manager()
        logging.info('正在初始化统一样式设置窗口')
        self._build_ui()
        self.reload_all()
        self.resize(760, 560)

    #  ----------------------------- UI 构建 -----------------------------
    def _build_ui(self):
        self.setWindowTitle(self.lang_mgr.t('dialogs', 'settings', default='设置'))

        main_layout = QVBoxLayout(self)

        top = QHBoxLayout()
        self.nav = QListWidget()
        self.nav.setFixedWidth(170)
        self.nav.setObjectName('settingsNavList')

        self.stack = QStackedWidget()

        #  各分栏页
        self.page_theme = self._build_theme_page()
        self.page_font = self._build_font_page()
        self.page_plugin = self._build_plugin_page()
        self.page_assoc = self._build_assoc_page()
        self.page_lang = self._build_language_page()
        self.page_lt = self._build_lt_page()
        self.page_log = self._build_log_page()
        self.page_misc = self._build_misc_page()

        for page in (self.page_theme, self.page_font, self.page_plugin,
                     self.page_assoc, self.page_lang, self.page_lt,
                     self.page_log, self.page_misc):
            self.stack.addWidget(page)

        top.addWidget(self.nav)
        top.addWidget(self.stack, 1)
        main_layout.addLayout(top)

        #  底部关闭按钮
        bottom = QHBoxLayout()
        bottom.addStretch(1)
        self.close_btn = QPushButton(self.lang_mgr.t('dialogs', 'close', default='关闭'))
        self.close_btn.setObjectName('settingsCloseBtn')
        self.close_btn.clicked.connect(self.close)
        bottom.addWidget(self.close_btn)
        main_layout.addLayout(bottom)

        self.nav.currentRowChanged.connect(self.stack.setCurrentIndex)
        self.populate_nav()
        #  顺序注意：必须在 populate_nav() 之后再设当前行。QListWidget 此时为空，
        #  先 setCurrentRow(0) 会设置失败（row 仍为 -1），导航高亮与页面都停在第 0 页；
        #  而页面切换依赖 currentRowChanged 信号。
        self.nav.setCurrentRow(0)
        self.stack.setCurrentIndex(0)

    def select_page(self, name):
        """按名称切到指定设置页（theme/font/plugin/assoc/language/lt/log/misc）。"""
        pages = {
            'theme': self.page_theme,
            'font': self.page_font,
            'plugin': self.page_plugin,
            'assoc': self.page_assoc,
            'language': self.page_lang,
            'lt': self.page_lt,
            'log': self.page_log,
            'misc': self.page_misc,
        }
        page = pages.get(name)
        if page is None:
            return False
        idx = self.stack.indexOf(page)
        if idx >= 0:
            self.stack.setCurrentIndex(idx)
            self.nav.setCurrentRow(min(idx, self.nav.count() - 1))
        return True

    def populate_nav(self):
        self.nav.clear()
        names = [
            self._t_theme(),
            self._t_font(),
            self._t_plugin(),
            self._t_assoc(),
            self._t_language(),
            self._t_lt_check(),
            self._t_logs(),
            self._t_advanced(),
        ]
        for name in names:
            it = QListWidgetItem(name)
            it.setSizeHint(QSize(0, 30))
            self.nav.addItem(it)

    def _section_title(self, text):
        lbl = QLabel(text)
        f = lbl.font()
        f.setBold(True)
        lbl.setFont(f)
        return lbl

    #  helper translation shortcuts w/ defaults
    def _t(self, *keys, default=None, **kwargs):
        #  透传格式参数（如 plugins.name_list 的 name/file/perms），否则格式化
        #  translation 带占位符时会被直接 TypeError。
        return self.lang_mgr.t(*keys, default=default, **kwargs)

    def _t_theme(self):
        return self._t('settings', 'section_theme', default='外观与主题')

    def _t_font(self):
        return self._t('settings', 'section_font', default='字体')

    def _t_plugin(self):
        return self._t('settings', 'section_plugin', default='插件')

    def _t_assoc(self):
        return self._t('settings', 'section_assoc', default='默认打开方式')

    def _t_language(self):
        return self._t('settings', 'section_language', default='语言')

    def _t_logs(self):
        return self._t('settings', 'section_logs', default='日志维护')

    def _t_advanced(self):
        return self._t('settings', 'section_advanced', default='高级选项')

    def _t_lt_check(self):
        return self._t('settings', 'section_lt', default='语法检查 (LanguageTool)')

    #  --------------------- LanguageTool(LT) 语法检查页 ---------------------
    def _build_lt_page(self):
        page = QWidget()
        v = QVBoxLayout(page)
        v.addWidget(self._section_title(self._t_lt_check()))

        #  总开关 + 说明
        self.chk_lt_auto = QCheckBox(
            self._t('settings', 'lt_auto', default='输入停顿后自动检查非代码文本（实时红色波浪线）'))
        self.chk_lt_auto.setChecked(bool(config_manager.get('lt_auto_check', True)))
        self.chk_lt_auto.toggled.connect(self._on_lt_auto_toggled)
        v.addWidget(self.chk_lt_auto)

        hint = QLabel(self._t(
            'settings', 'lt_hint',
            default='LanguageTool 提供严谨的语法/拼写检查。需下载一次引擎到本地 pack 目录'
                    '（含约 25 种语言规则）。勾选要检查的语言并点击“下载并启用”即可。'
                    '下载优先走 gh-proxy 加速，主窗口底部状态栏会显示进度。'
                    '未下载时应用不联网、不驻留 Java。'))
        hint.setWordWrap(True)
        v.addWidget(hint)

        #  状态标签
        self.lt_status = QLabel('...')
        self.lt_status.setWordWrap(True)
        v.addWidget(self.lt_status)

        #  下载进度条（与主窗口状态栏同步刷新）
        self.lt_progress_bar = QProgressBar()
        self.lt_progress_bar.setRange(0, 100)
        self.lt_progress_bar.setValue(0)
        self.lt_progress_bar.setTextVisible(True)
        self.lt_progress_bar.setVisible(False)
        v.addWidget(self.lt_progress_bar)

        #  语言候选（checkbox 列表）
        v.addWidget(QLabel(self._t('settings', 'lt_pick', default='要启用 LanguageTool 检查的语言：')))
        self.lt_lang_list = QListWidget()
        self.lt_lang_list.setWordWrap(True)
        from app import lt_integration as _lti
        self._lt_offered = list(getattr(_lti, 'OFFERED_FORMAT_LANGS', []))
        self._lt_box_map = {}
        enabled = set(config_manager.get('lt_enabled_format_langs', []) or [])
        for fmt, disp in self._lt_offered:
            it = QListWidgetItem(disp)
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Checked if fmt in enabled
                            else Qt.CheckState.Unchecked)
            it.setData(Qt.ItemDataRole.UserRole, fmt)
            self.lt_lang_list.addItem(it)
            self._lt_box_map[fmt] = it
        v.addWidget(self.lt_lang_list, 1)

        #  操作行
        ops = QHBoxLayout()
        self.center_rich_btn = QPushButton(
            self._t('settings', 'lt_download_enable',
                    default='下载 LanguageTool 并启用所选'))
        self.center_rich_btn.clicked.connect(self._on_lt_download_enable)
        self.remember_btn = QPushButton(
            self._t('settings', 'lt_apply_enable', default='仅保存所选语言'))
        self.remember_btn.clicked.connect(self._on_lt_apply_enable)
        self.remove_btn = QPushButton(
            self._t('settings', 'lt_remove', default='移除已缓存引擎并停止'))
        self.remove_btn.clicked.connect(self._on_lt_remove)
        ops.addWidget(self.center_rich_btn)
        ops.addWidget(self.remember_btn)
        ops.addWidget(self.remove_btn)
        v.addLayout(ops)

        self._refresh_lt_status()
        return page

    def _refresh_lt_status(self):
        """刷新状态标签与按钮可用性（在主线程）。"""
        try:
            from app import lt_integration as lti
            inst = lti.is_installed()
            size = lti.pack_size_mb()
            if inst:
                text = (self._t('settings', 'lt_installed',
                                default='引擎已就绪（本地占用约 {size} MB），可自动检查所选语言。')
                        .format(size=size))
                self.center_rich_btn.setText(
                    self._t('settings', 'lt_already_installed',
                            default='引擎已下载 · 再次保存所选语言'))
                self.center_rich_btn.setEnabled(True)
                self.remove_btn.setEnabled(True)
            else:
                text = self._t('settings', 'lt_not_installed',
                               default='引擎未就绪：勾选语言后点击“下载 LanguageTool 并启用所选”。'
                                       '若网络受限，可先把 LanguageTool-6.8.zip 放到本地 pack 目录后重试（将自动离线安装）。')
                self.center_rich_btn.setEnabled(True)
                self.remove_btn.setEnabled(False)
            self.lt_status.setText(text)
        except Exception as e:
            logging.exception('刷新 LT 状态失败')
            self.lt_status.setText(str(e))

    def _selected_formats(self):
        out = []
        for fmt, it in self._lt_box_map.items():
            if it.checkState() == Qt.CheckState.Checked:
                out.append(fmt)
        return out

    def _on_lt_auto_toggled(self, on):
        """自动检查总开关变化：写回配置，并即时清理/重查当前文件的红线。"""
        config_manager.set('lt_auto_check', bool(on))
        editor = getattr(self.parent_window, 'text_edit', None)
        if editor is not None:
            from app.advanced_text_edit import (reset_lt_ready_flag,
                                                  shutdown_lt_checkers)
            reset_lt_ready_flag()
            if hasattr(editor, 'clear_lt_marks'):
                editor.clear_lt_marks()
            if not on:
                #  关闭自动实时检查时，不再驻留 Java 服务器以省资源
                shutdown_lt_checkers()

    def _on_lt_apply_enable(self):
        """仅保存所选语言启用与否（引擎需已下载才真正生效）。"""
        sel = self._selected_formats()
        config_manager.set('lt_enabled_format_langs', sel)
        from app.advanced_text_edit import reset_lt_ready_flag
        reset_lt_ready_flag()
        QMessageBox.information(
            self, self._t('settings', 'section_lt', default='语法检查'),
            self._t('settings', 'lt_saved', default='已保存所选语言。勾选语言在引擎就绪后自动生效。'))

    def _on_lt_download_enable(self):
        """下载引擎（首次）并把所选语言设为启用。漫长操作在后台线程完成。"""
        from app.advanced_text_edit import reset_lt_ready_flag
        #  先在 UI 层面保存语言，避免用户等待
        sel = self._selected_formats()
        config_manager.set('lt_enabled_format_langs', sel)
        self.remove_btn.setEnabled(False)
        self.center_rich_btn.setText(self._t('settings', 'lt_downloading',
                                             default='正在下载引擎（约 200MB，请等待首次完成）...'))
        self.center_rich_btn.setEnabled(False)
        self.lt_status.setText(self._t(
            'settings', 'lt_download_log',
            default='下载与解包需数分钟，请勿关闭设置窗口；进度同时显示在主窗口状态栏。'))
        self.lt_progress_bar.setRange(0, 100)
        self.lt_progress_bar.setValue(0)
        self.lt_progress_bar.setFormat('0%')
        self.lt_progress_bar.setVisible(True)

        #  主窗口状态栏同步显示进度条
        try:
            parent_window = getattr(self, 'parent_window', None)
            if parent_window is not None and hasattr(parent_window, 'start_lt_download_progress'):
                parent_window.start_lt_download_progress()
        except Exception:
            logging.exception('启动状态栏下载进度失败')

        #  进度轮询：后台线程只写快照，主线程定时读取后更新控件（避免跨线程操作 UI）
        if getattr(self, '_lt_progress_timer', None) is None:
            self._lt_progress_timer = QTimer(self)
            self._lt_progress_timer.setInterval(300)
            self._lt_progress_timer.timeout.connect(self._update_lt_progress)
        self._lt_progress_timer.start()

        from app.app_utils import run_in_background

        def _work():
            try:
                from app import lt_integration as lti
                ok = lti.download_lt_now()
            except Exception as e:
                return False, str(e)
            return ok, ''

        def _done(res):
            timer = getattr(self, '_lt_progress_timer', None)
            if timer is not None:
                timer.stop()
            self.center_rich_btn.setEnabled(True)
            self.lt_progress_bar.setVisible(False)
            try:
                self.parent_window._hide_lt_download_progress()
            except Exception:
                pass
            reset_lt_ready_flag()          #  让编辑器能立刻识别引擎就绪
            try:
                ok = bool(res[0]) if isinstance(res, tuple) else bool(res)
                err = res[1] if isinstance(res, tuple) and len(res) > 1 else ''
            except Exception:
                ok, err = False, str(res)
            if ok:
                QMessageBox.information(
                    self, self._t('settings', 'section_lt', default='语法检查'),
                    self._t('settings', 'lt_done',
                            default='LanguageTool 已就绪，勾选语言的自动语法红线已启用。'))
            else:
                QMessageBox.warning(
                    self, self._t('settings', 'section_lt', default='语法检查'),
                    self._t('settings', 'lt_failed', default='下载失败：{err}').format(
                        err=err or self._t('settings', 'lt_unknown_error', default='未知错误')))
            self._refresh_lt_status()

        run_in_background(_work, on_done=_done)

    def _update_lt_progress(self):
        """把后台下载进度快照刷新到状态标签与进度条（主线程定时调用）。"""
        try:
            from app import lt_integration as lti
            p = lti.get_download_progress()
        except Exception:
            return
        stage = str(p.get('stage') or '')
        done = int(p.get('done') or 0)
        total = int(p.get('total') or 0)
        if stage == 'downloading':
            if total > 0:
                pct = max(0, min(100, int(done * 100 / total)))
                self.lt_progress_bar.setRange(0, 100)
                self.lt_progress_bar.setValue(pct)
                self.lt_progress_bar.setFormat(f'{pct}%')
                detail = self._t(
                    'settings', 'lt_progress',
                    default='正在下载引擎：{done:.1f} / {total:.1f} MB（{pct}%）…').format(
                        done=done / (1024 * 1024), total=total / (1024 * 1024), pct=pct)
            else:
                self.lt_progress_bar.setRange(0, 0)     # 服务器未给总长度：滚动等待
                self.lt_progress_bar.setFormat(f'{done / (1024 * 1024):.1f} MB')
                detail = self._t(
                    'settings', 'lt_progress_unknown',
                    default='正在下载引擎：已下载 {done:.1f} MB…').format(
                        done=done / (1024 * 1024))
            self.lt_status.setText(detail)
        elif stage == 'extracting':
            self.lt_progress_bar.setRange(0, 0)
            self.lt_progress_bar.setFormat(
                self._t('settings', 'lt_extract_short', default='解包中…'))
            self.lt_status.setText(self._t(
                'settings', 'lt_extracting', default='下载完成，正在解包引擎…'))

    def _on_lt_remove(self):
        """移除已缓存引擎并清空启用语言（停止自动红线）。"""
        reply = QMessageBox.question(
            self, self._t('settings', 'section_lt', default='语法检查'),
            self._t('settings', 'lt_confirm_remove',
                    default='确定移除本地 LanguageTool 引擎吗？（释放磁盘空间，并停用语言语法红线）'))
        if reply != QMessageBox.StandardButton.Yes:
            return
        config_manager.set('lt_enabled_format_langs', [])
        from app.advanced_text_edit import (reset_lt_ready_flag,
                                              shutdown_lt_checkers)
        shutdown_lt_checkers()          #  关掉所有 Java server
        reset_lt_ready_flag()
        from app import lt_integration as lti
        #  清空 UI 勾选
        for it in self._lt_box_map.values():
            it.setCheckState(Qt.CheckState.Unchecked)
        try:
            lti.remove_all_packs()
        except Exception:
            logging.exception('移除 LT 失败')
        self._refresh_lt_status()

    #  --------------------- 主题页 ---------------------
    def _build_theme_page(self):
        page = QWidget()
        v = QVBoxLayout(page)
        v.addWidget(self._section_title(self._t_theme()))
        hint = QLabel(self._t('settings', 'theme_hint', default='选择应用的主题，切换后立竿见影。'))
        hint.setWordWrap(True)
        v.addWidget(hint)

        row = QHBoxLayout()
        row.addWidget(QLabel(self._t('settings', 'theme_label', default='主题：')))
        self.theme_combo = QComboBox()
        self.theme_combo.currentIndexChanged.connect(self._on_theme_selected)
        row.addWidget(self.theme_combo, 1)
        v.addLayout(row)

        v.addStretch(1)
        return page

    def _load_theme_page(self):
        try:
            self.theme_combo.blockSignals(True)
            self.theme_combo.clear()
            self._theme_keys = []
            for key, name in get_available_themes():
                self._theme_keys.append(key)
                self.theme_combo.addItem(name)
            cur = current_theme_safe()
            if cur in self._theme_keys:
                self.theme_combo.setCurrentIndex(self._theme_keys.index(cur))
        finally:
            self.theme_combo.blockSignals(False)

    def _on_theme_selected(self, idx):
        if 0 <= idx < len(self._theme_keys):
            key = self._theme_keys[idx]
            config_manager.set('theme', key)
            if apply_theme(key):
                logging.info('主题已切换并保存: %s', key)

    #  --------------------- 字体页 ---------------------
    def _build_font_page(self):
        page = QWidget()
        v = QVBoxLayout(page)
        v.addWidget(self._section_title(self._t_font()))
        hint = QLabel(self._t('settings', 'font_hint', default='设置编辑器中显示的字体。'))
        hint.setWordWrap(True)
        v.addWidget(hint)

        info_row = QHBoxLayout()
        info_row.addWidget(QLabel(self._t('settings', 'current_font', default='当前字体：')))
        self.font_info = QLabel()
        info_row.addWidget(self.font_info, 1)
        v.addLayout(info_row)

        btn_row = QHBoxLayout()
        self.choose_font_btn = QPushButton(self._t('settings', 'choose_font_btn', default='选择字体...'))
        self.choose_font_btn.clicked.connect(self.choose_font)
        btn_row.addWidget(self.choose_font_btn)
        btn_row.addStretch(1)
        v.addLayout(btn_row)

        v.addStretch(1)
        return page

    def _reload_font_page(self):
        fam = config_manager.get('font_family', 'Microsoft YaHei')
        size = config_manager.get('font_size', 10)
        self.font_info.setText(f'{fam} {size}pt')

    def choose_font(self):
        from PySide6.QtWidgets import QFontDialog
        cur = None
        if getattr(self.parent_window, 'text_edit', None) is not None:
            cur = self.parent_window.text_edit.font()
        font, ok = QFontDialog.getFont(cur, self,
                                       self._t('dialogs', 'select_font', default='选择字体'))
        if ok:
            config_manager.set('font_family', font.family())
            config_manager.set('font_size', font.pointSize())
            if getattr(self.parent_window, 'text_edit', None) is not None:
                self.parent_window.text_edit.setFont(font)
            logging.info('设置字体: %s %dpt', font.family(), font.pointSize())
            self._reload_font_page()

    #  --------------------- 插件页 ---------------------
    def _build_plugin_page(self):
        page = QWidget()
        v = QVBoxLayout(page)
        v.addWidget(self._section_title(self._t_plugin()))
        hint = QLabel(self._t('settings',
                              'plugin_hint',
                              default='查看 / 管理插件目录中的插件。更多操作请使用下方按钮。'))
        hint.setWordWrap(True)
        v.addWidget(hint)

        self.plugin_list = QListWidget()
        self.plugin_list.setAlternatingRowColors(True)
        self.plugin_list.itemDoubleClicked.connect(self._on_plugin_double_clicked)
        v.addWidget(self.plugin_list, 1)

        btns = QHBoxLayout()
        self.refresh_plugin_btn = QPushButton(self._t('dialogs', 'refresh', default='刷新'))
        self.refresh_plugin_btn.clicked.connect(self.refresh_plugin_list)
        self.delete_plugin_btn = QPushButton(self._t('dialogs', 'delete', default='删除'))
        self.delete_plugin_btn.clicked.connect(self.delete_selected_plugin)
        self.load_plugin_btn = QPushButton(self._t('plugin_menu', 'load_plugin', default='加载插件'))
        self.load_plugin_btn.clicked.connect(self._call_parent_plugin_load)
        self.exec_plugin_btn = QPushButton(self._t('plugin_menu', 'exec_plugin', default='执行插件'))
        self.exec_plugin_btn.clicked.connect(self._call_parent_plugin_exec)
        self.open_dir_btn = QPushButton(self._t('plugins', 'open_dir', default='打开插件目录'))
        self.open_dir_btn.clicked.connect(self._call_parent_plugin_open_dir)
        btns.addWidget(self.refresh_plugin_btn)
        btns.addWidget(self.delete_plugin_btn)
        btns.addWidget(self.load_plugin_btn)
        btns.addWidget(self.exec_plugin_btn)
        btns.addWidget(self.open_dir_btn)
        btns.addStretch(1)
        v.addLayout(btns)
        return page

    def _call_parent_plugin_load(self):
        if getattr(self.parent_window, 'loadPlugin', None):
            self.parent_window.loadPlugin()
        self.refresh_plugin_list()

    def _call_parent_plugin_exec(self):
        if getattr(self.parent_window, 'executePlugin', None):
            self.parent_window.executePlugin()

    def _call_parent_plugin_open_dir(self):
        if getattr(self.parent_window, 'openPluginFolder', None):
            self.parent_window.openPluginFolder()
            return
        try:
            os.makedirs(plugin_manager.PLUGINS_DIR, exist_ok=True)
            from PySide6.QtGui import QDesktopServices
            from PySide6.QtCore import QUrl
            QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.abspath(plugin_manager.PLUGINS_DIR)))
        except Exception:
            logging.exception('打开插件目录失败')

    def _plugin_type_text(self, name):
        if plugin_manager.is_node_plugin(name):
            return self._t('plugins', 'type_node', default='Node.js')
        return self._t('plugins', 'type_qss', default='样式')

    def _plugin_perm_text(self, name):
        try:
            perms = plugin_manager.plugin_permissions(name)
        except Exception:
            perms = []
        if not perms:
            return self._t('plugins', 'perms_none', default='无')
        return ', '.join(self._t('plugins', 'perm_' + str(p), default=str(p)) for p in perms)

    def _on_plugin_double_clicked(self, item):
        name = item.data(Qt.ItemDataRole.UserRole)
        if not name:
            return
        parent = self.parent_window
        if parent is not None and hasattr(parent, 'runPluginByName'):
            parent.runPluginByName(name)

    def reload_plugin_page(self):
        self.refresh_plugin_list()

    def refresh_plugin_list(self):
        self.plugin_list.clear()
        plugins = plugin_manager.get_available_plugins()
        for name in plugins:
            disp = name
            try:
                disp = plugin_manager.plugin_display_name(name)
            except Exception:
                pass
            perm_text = self._plugin_perm_text(name)
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, name)
            item.setText(f"{disp}  [{self._plugin_type_text(name)}]")
            # 界面显示权限摘要，避免每次都靠悬停提示查看
            item.setToolTip(self._t('plugins', 'name_list',
                                    name=disp, file=name, perms=perm_text,
                                    default=f'{disp}\n文件: {name}\n权限: {perm_text}'))
            self.plugin_list.addItem(item)

    def delete_selected_plugin(self):
        from PySide6.QtWidgets import QMessageBox
        items = self.plugin_list.selectedItems()
        if not items:
            QMessageBox.warning(self,
                                self._t('messages', 'warning', default='警告'),
                                self._t('dialogs', 'select_plugin_first', default='请先选择要删除的插件'))
            return
        for item in items:
            name = item.data(Qt.ItemDataRole.UserRole) or item.text()
            answer = QMessageBox.question(
                self,
                self._t('dialogs', 'delete', default='删除'),
                self._t('messages', 'confirm_delete_plugin', plugin=name,
                        default=f'确定要删除插件 {name} 吗？'),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                continue
            path = os.path.join(plugin_manager.PLUGINS_DIR, name)
            try:
                os.remove(path)
                plugin_manager.remove_loaded_plugin(name)
                self.plugin_list.takeItem(self.plugin_list.row(item))
            except Exception as e:
                logging.exception('删除插件失败: %s', e)
                QMessageBox.critical(self, self._t('messages', 'error', default='错误'),
                                     self._t('messages', 'delete_plugin_failed', error=str(e),
                                             default=f'删除插件失败: {e}'))

    #  --------------------- 文件关联页（默认打开方式） ---------------------
    def _build_assoc_page(self):
        page = QWidget()
        v = QVBoxLayout(page)
        v.addWidget(self._section_title(self._t_assoc()))
        hint = QLabel(self._t('settings',
                              'assoc_hint',
                              default='注册 / 注销“云墨笔记”对常见文本文件类型的默认打开方式。'))
        hint.setWordWrap(True)
        v.addWidget(hint)

        info = QLabel(self._t('settings', 'assoc_supported',
                              default='支持类型：.txt .py .json .yaml .yml .xml .html .htm '
                                       '.css .qss .md .markdown .ini .log .dat .js'))
        info.setWordWrap(True)
        v.addWidget(info)

        v.addSpacing(12)
        g1 = QGridLayout()
        self.register_assoc_btn = QPushButton(self._t('system_menu', 'register_assoc', default='注册文件关联'))
        self.register_assoc_btn.clicked.connect(self.register_assoc)
        self.unregister_assoc_btn = QPushButton(self._t('system_menu', 'unregister_assoc', default='注销文件关联'))
        self.unregister_assoc_btn.clicked.connect(self.unregister_assoc)
        g1.addWidget(self.register_assoc_btn, 0, 0)
        g1.addWidget(self.unregister_assoc_btn, 0, 1)
        v.addLayout(g1)
        v.addStretch(1)
        return page

    def register_assoc(self):
        from PySide6.QtWidgets import QMessageBox
        reply = QMessageBox.question(
            self,
            self._t('messages', 'confirm_register_assoc_title', default='确认注册'),
            self._t('messages', 'confirm_register_assoc'),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if reply != QMessageBox.StandardButton.Yes:
            return
        try:
            ok = system_integration.register_file_associations()
        except Exception:
            logging.exception('注册文件关联失败')
            ok = False
        if ok:
            QMessageBox.information(self, self._t('messages', 'success', default='成功'),
                                    self._t('messages', 'register_assoc_success'))
        else:
            QMessageBox.critical(self, self._t('messages', 'failed', default='失败'),
                                 self._t('messages', 'register_assoc_failed'))

    def unregister_assoc(self):
        from PySide6.QtWidgets import QMessageBox
        reply = QMessageBox.question(
            self,
            self._t('messages', 'confirm_unregister_assoc_title', default='确认注销'),
            self._t('messages', 'confirm_unregister_assoc'),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if reply != QMessageBox.StandardButton.Yes:
            return
        try:
            ok = system_integration.unregister_file_associations()
        except Exception:
            logging.exception('注销文件关联失败')
            ok = False
        if ok:
            QMessageBox.information(self, self._t('messages', 'success', default='成功'),
                                    self._t('messages', 'unregister_assoc_success'))
        else:
            QMessageBox.critical(self, self._t('messages', 'failed', default='失败'),
                                 self._t('messages', 'unregister_assoc_failed'))

    #  --------------------- 语言页 ---------------------
    def _build_language_page(self):
        page = QWidget()
        v = QVBoxLayout(page)
        v.addWidget(self._section_title(self._t_language()))
        hint = QLabel(self._t('settings',
                              'language_hint',
                              default='切换界面语言。切换后需要重启应用才能完全生效。'))
        hint.setWordWrap(True)
        v.addWidget(hint)

        #  搜索框
        search_row = QHBoxLayout()
        search_row.addWidget(QLabel(self._t('settings', 'language_search', default='搜索语言：')))
        self.lang_search_edit = QLineEdit()
        self.lang_search_edit.setPlaceholderText(
            self._t('settings', 'language_search_placeholder', default='输入语言名称或代码进行筛选...'))
        self.lang_search_edit.setClearButtonEnabled(True)
        self.lang_search_edit.textChanged.connect(self._filter_languages)
        search_row.addWidget(self.lang_search_edit, 1)
        v.addLayout(search_row)

        row = QHBoxLayout()
        row.addWidget(QLabel(self._t('settings', 'language_label', default='界面语言：')))
        self.lang_combo = QComboBox()
        row.addWidget(self.lang_combo, 1)
        self.apply_language_btn = QPushButton(self._t('settings', 'apply_language_btn', default='应用并重启'))
        logging.debug("连接语言应用按钮")
        self.apply_language_btn.clicked.connect(self.apply_language_selection)
        row.addWidget(self.apply_language_btn)
        v.addLayout(row)
        v.addStretch(1)
        return page

    def _reload_language_page(self):
        self.lang_combo.clear()
        self._lang_codes = []
        langs = self.lang_mgr.get_available_languages()
        current = config_manager.get('language', 'zh-CN')
        order = [c for c in langs]  #  保持语言管理器定义的顺序
        for code in order:
            self._lang_codes.append(code)
            self.lang_combo.addItem(langs[code])
        if current in self._lang_codes:
            self.lang_combo.setCurrentIndex(self._lang_codes.index(current))
        #  重置搜索框并刷新过滤
        if hasattr(self, 'lang_search_edit'):
            self.lang_search_edit.clear()
        self._filter_languages()

    def _filter_languages(self):
        """根据搜索框内容过滤语言下拉框中的选项。"""
        if not hasattr(self, 'lang_combo'):
            return
        keyword = self.lang_search_edit.text().strip().lower() if hasattr(self, 'lang_search_edit') else ''
        #  保存当前选中项
        current_code = None
        idx = self.lang_combo.currentIndex()
        if 0 <= idx < len(self._lang_codes):
            current_code = self._lang_codes[idx]
        #  重建下拉框
        self.lang_combo.blockSignals(True)
        self.lang_combo.clear()
        self._lang_codes_filtered = []
        langs = self.lang_mgr.get_available_languages()
        for code in self._lang_codes:
            display = langs.get(code, code)
            if not keyword or keyword in code.lower() or keyword in display.lower():
                self._lang_codes_filtered.append(code)
                self.lang_combo.addItem(display)
        self.lang_combo.blockSignals(False)
        #  恢复选中项
        if current_code and current_code in self._lang_codes_filtered:
            self.lang_combo.setCurrentIndex(self._lang_codes_filtered.index(current_code))
        elif self.lang_combo.count() > 0:
            self.lang_combo.setCurrentIndex(0)

    def apply_language_selection(self):
        logging.debug("函数调用成功")
        idx = self.lang_combo.currentIndex()
        if idx < 0:
            logging.warning('未选择语言')
            return
        #  优先使用过滤后的映射，兼容未过滤情况
        codes = getattr(self, '_lang_codes_filtered', None) or self._lang_codes
        if idx >= len(codes):
            logging.warning('语言索引越界')
            return
        code = codes[idx]
        config_manager.set('language', code)
        try:
            init_language_manager(code)
        except Exception:
            logging.exception('立即初始化语言管理器失败: %s', code)
        #  复用主窗口的切换逻辑（确认 + 优雅重启）
        if getattr(self.parent_window, 'changeLanguage', None):
            self.parent_window.changeLanguage(code)
            return
        if self.lang_mgr.change_language(code):
            QMessageBox.information(
                self,
                self._t('settings', 'section_language', default='语言'),
                self._t('language_messages', 'language_changed_message', default='语言已切换，需要重启应用程序才能完全生效。')
            )

    #  --------------------- 日志页 ---------------------
    def _build_log_page(self):
        page = QWidget()
        v = QVBoxLayout(page)
        v.addWidget(self._section_title(self._t_logs()))
        hint = QLabel(self._t('settings',
                              'log_hint',
                              default='清理位于日志目录下的运行日志文件。'))
        hint.setWordWrap(True)
        v.addWidget(hint)
        self.clear_logs_btn = QPushButton(self._t('system_menu', 'clear_logs', default='清理日志'))
        self.clear_logs_btn.clicked.connect(self.clear_logs)
        v.addWidget(self.clear_logs_btn)
        v.addStretch(1)
        return page

    def clear_logs(self):
        if getattr(self.parent_window, 'clearLogs', None):
            self.parent_window.clearLogs()

    #  --------------------- 高级/其它页 ---------------------
    def _build_misc_page(self):
        page = QWidget()
        v = QVBoxLayout(page)
        v.addWidget(self._section_title(self._t_advanced()))
        hint = QLabel(self._t('settings', 'misc_hint',
                              default='其余杂项配置。勾选后点击“保存选项”写入配置文件。'))
        hint.setWordWrap(True)
        v.addWidget(hint)

        self.chk_syntax_highlight = QCheckBox(self._t('settings', 'misc_syntax_highlight', default='启用语法高亮'))
        self.chk_syntax_check = QCheckBox(self._t('settings', 'misc_syntax_check', default='启用自动语法检查'))
        self.chk_autosave = QCheckBox(self._t('settings', 'misc_auto_save', default='启用自动保存'))
        self.chk_backup = QCheckBox(self._t('settings', 'misc_backup', default='启用文件备份'))
        for chk in (self.chk_syntax_highlight, self.chk_syntax_check,
                    self.chk_autosave, self.chk_backup):
            v.addWidget(chk)

        v.addSpacing(8)
        interval_row = QHBoxLayout()
        interval_row.addWidget(QLabel(self._t('settings', 'misc_interval', default='自动保存间隔(秒)：')))
        self.spin_interval = QSpinBox()
        self.spin_interval.setRange(5, 86400)
        self.spin_interval.setSuffix(' s')
        interval_row.addWidget(self.spin_interval)
        interval_row.addStretch(1)
        v.addLayout(interval_row)

        self.save_misc_btn = QPushButton(self._t('settings', 'save_misc_btn', default='保存选项'))
        self.save_misc_btn.clicked.connect(self.save_misc_options)
        v.addWidget(self.save_misc_btn)
        v.addStretch(1)
        return page

    def _reload_misc_page(self):
        self.chk_syntax_highlight.setChecked(bool(config_manager.get('syntax_highlighting_enabled', True)))
        self.chk_syntax_check.setChecked(bool(config_manager.get('syntax_checking_enabled', True)))
        self.chk_autosave.setChecked(bool(config_manager.get('auto_save_enabled', False)))
        self.chk_backup.setChecked(bool(config_manager.get('backup_enabled', True)))
        try:
            interval = int(config_manager.get('auto_save_interval', 300))
        except (TypeError, ValueError):
            interval = 300
        self.spin_interval.setValue(interval)

    def save_misc_options(self):
        config_manager.set('syntax_highlighting_enabled', self.chk_syntax_highlight.isChecked())
        config_manager.set('syntax_checking_enabled', self.chk_syntax_check.isChecked())
        config_manager.set('auto_save_enabled', self.chk_autosave.isChecked())
        config_manager.set('backup_enabled', self.chk_backup.isChecked())
        config_manager.set('auto_save_interval', self.spin_interval.value())
        QMessageBox.information(self, self._t('messages', 'success', default='成功'),
                                self._t('settings', 'misc_saved', default='高级选项已保存。'))

    #  --------------------- 统一刷新 ---------------------
    def reload_all(self):
        self._load_theme_page()
        self._reload_font_page()
        self.reload_plugin_page()
        self._reload_language_page()
        self._reload_misc_page()


#  便捷函数：弹出统一样式设置窗口（供菜单栏入口调用）。
def open_settings_dialog(parent=None):
    """弹出统一样式设置窗口。"""
    dialog = SettingsDialog(parent)
    dialog.exec()
    return dialog
