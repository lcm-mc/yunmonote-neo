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
from PySide6.QtCore import *
from language_manager import get_language_manager
from app import plugin_manager
from app.app_utils import run_in_background


class PluginManagementDialog(QDialog):
    """插件管理对话框"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.parent_window = parent
        self.lang_mgr = get_language_manager()
        logging.info("正在初始化插件管理对话框")
        self.initUI()

    def initUI(self):
        self.setWindowTitle(self.lang_mgr.t('dialogs','plugin_management', default='插件管理'))
        self.resize(560, 420)

        layout = QVBoxLayout()

        hint = QLabel(self.lang_mgr.t('messages', 'plugin_manager_hint', default='插件目录中的文件（双击运行 Node.js 插件）：'))
        hint.setWordWrap(True)
        layout.addWidget(hint)

        #  插件列表
        self.plugin_list = QListWidget()
        self.plugin_list.setAlternatingRowColors(True)
        self.plugin_list.itemDoubleClicked.connect(self._on_item_double_clicked)
        self.refreshPluginList()
        layout.addWidget(self.plugin_list)# 你的胆子真是肥嘟嘟的


        #  按钮布局
        button_layout = QHBoxLayout()

        self.refresh_btn = QPushButton(self.lang_mgr.t('dialogs','refresh', default='刷新'))
        self.refresh_btn.clicked.connect(self.refreshPluginList)
        button_layout.addWidget(self.refresh_btn)

        self.run_btn = QPushButton(self.lang_mgr.t('plugins','run_btn', default='运行'))
        self.run_btn.clicked.connect(self.runSelectedPlugin)
        button_layout.addWidget(self.run_btn)

        self.open_dir_btn = QPushButton(self.lang_mgr.t('plugins','open_dir', default='打开插件目录'))
        self.open_dir_btn.clicked.connect(self.openPluginFolder)
        button_layout.addWidget(self.open_dir_btn)

        self.delete_btn = QPushButton(self.lang_mgr.t('dialogs','delete', default='删除'))
        self.delete_btn.clicked.connect(self.deleteSelectedPlugin)
        button_layout.addWidget(self.delete_btn)

        self.close_btn = QPushButton(self.lang_mgr.t('dialogs','close', default='关闭'))
        self.close_btn.clicked.connect(self.close)              #  ：）
        button_layout.addWidget(self.close_btn)

        layout.addLayout(button_layout)
        self.setLayout(layout)

    def _type_of(self, name):
        if plugin_manager.is_node_plugin(name):
            return self.lang_mgr.t('plugins', 'type_node', default='Node.js')
        return self.lang_mgr.t('plugins', 'type_qss', default='样式')

    def _perm_label(self, perm):
        return self.lang_mgr.t('plugins', 'perm_' + str(perm), default=str(perm))

    def _populate(self, names):
        self.plugin_list.clear()
        for name in names:
            disp = name
            try:
                disp = plugin_manager.plugin_display_name(name)
            except Exception:
                pass
            perms = []
            try:
                perms = plugin_manager.plugin_required_permissions(name)
            except Exception:
                perms = []
            perm_text = ', '.join(self._perm_label(p) for p in perms) if perms else self.lang_mgr.t('plugins', 'perms_none', default='无')
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, name)
            item.setText(f"{disp}  [{self._type_of(name)}]")
            item.setToolTip(self.lang_mgr.t('plugins', 'name_list',
                                            name=disp, file=name, perms=perm_text, default=f'{disp}\n文件: {name}\n权限: {perm_text}'))
            self.plugin_list.addItem(item)

    def refreshPluginList(self):
        """刷新插件列表（后台读取以避免阻塞）。"""
        self.plugin_list.clear()

        def _get():
            return plugin_manager.get_available_plugins()

        def _on_done(res):
            try:
                self._populate(res)
            except Exception:
                logging.exception("更新插件列表失败")

        run_in_background(_get, on_done=_on_done, on_error=lambda e: logging.error(f"获取插件列表异常: {e}"))

    def _selected_plugin_name(self):
        item = self.plugin_list.currentItem()
        if item is None:
            return None
        return item.data(Qt.ItemDataRole.UserRole)

    def _on_item_double_clicked(self, item):
        name = item.data(Qt.ItemDataRole.UserRole)
        if not name:
            return
        self._run_plugin(name)

    def _run_plugin(self, name):
        parent = self.parent_window
        if plugin_manager.is_node_plugin(name):
            perms = plugin_manager.plugin_required_permissions(name)
            if perms:
                perm_text = ', '.join(self._perm_label(p) for p in perms)
                if not self._warn_high_permissions(name, perms, perm_text):
                    return
        if parent is None or not hasattr(parent, 'runPluginByName'):
            from app.node_plugin_host import NodePluginHost
            host = NodePluginHost(None, os.path.join(plugin_manager.PLUGINS_DIR, name))
            old = getattr(self, '_standalone_host', None)
            if old is not None:
                try:
                    old.stop()
                except Exception:
                    pass
            self._standalone_host = host
            host.start(on_finish=self._on_standalone_finish,
                       on_started=lambda: logging.info("独立插件宿主已启动: %s", name))
            return
        parent.runPluginByName(name)

    def _on_standalone_finish(self, success, output, started=True):
        if not success:
            QMessageBox.warning(self, self.lang_mgr.t('messages', 'warning', default='警告'),
                                str(output or self.lang_mgr.t('messages', 'plugin_start_failed',
                                                              plugin='', output='', default=str(output))))

    def _warn_high_permissions(self, name, perms, perm_text):
        """高风险权限（exec / filesystem / open）运行前二次确认；其余权限不打断。"""
        from app.node_plugin_host import HIGH_RISK_PERMISSIONS
        risky = [p for p in perms if p in HIGH_RISK_PERMISSIONS]
        if not risky:
            return True
        risky_text = ', '.join(self._perm_label(p) for p in risky)
        reply = QMessageBox.warning(
            self, self.lang_mgr.t('messages', 'confirm', default='确认运行'),
            self.lang_mgr.t('plugins', 'confirm_high_risk_run', name=name, perms=risky_text,
                            default=f'插件 {name} 请求高风险权限：{risky_text}\n'
                                    '它会执行外部命令或访问本地文件，请确认来源可信后再运行。'),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        return reply == QMessageBox.StandardButton.Yes

    def runSelectedPlugin(self):
        name = self._selected_plugin_name()
        if not name:
            QMessageBox.warning(self, self.lang_mgr.t('messages', 'warning', default='警告'),
                                self.lang_mgr.t('messages', 'select_plugin_first', default='请先选择插件'))
            return
        self._run_plugin(name)

    def openPluginFolder(self):
        parent = self.parent_window
        if parent is not None and hasattr(parent, 'openPluginFolder'):
            parent.openPluginFolder()
            return
        try:
            os.makedirs(plugin_manager.PLUGINS_DIR, exist_ok=True)
            from PySide6.QtGui import QDesktopServices
            QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.abspath(plugin_manager.PLUGINS_DIR)))
        except Exception:
            logging.exception("打开插件目录失败")

    def deleteSelectedPlugin(self):
        """删除选中的插件"""
        selected_items = self.plugin_list.selectedItems()
        if not selected_items:
            QMessageBox.warning(self, self.lang_mgr.t('messages','warning', default='警告'), self.lang_mgr.t('dialogs','select_plugin_first', default='请先选择要删除的插件'))
            logging.warning("用户尝试删除插件但未选择任何插件")
            return

        for item in selected_items:
            plugin_name = item.data(Qt.ItemDataRole.UserRole) or item.text()
            reply = QMessageBox.question(
                self, self.lang_mgr.t('messages','confirm', default='确认删除'), self.lang_mgr.t('dialogs','confirm_delete_plugin', plugin=plugin_name, default=f'确定要删除插件 {plugin_name} 吗？'),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
            )
            logging.info(f"用户尝试删除插件 {plugin_name}, 用户选择: {'Yes' if reply == QMessageBox.StandardButton.Yes else 'No'}")

            if reply == QMessageBox.StandardButton.Yes:
                #  使用绝对插件目录（与 plugin_manager.PLUGINS_DIR 一致，不依赖 CWD）
                plugin_path = os.path.join(plugin_manager.PLUGINS_DIR, plugin_name)
                try:
                    os.remove(plugin_path)
                    # 同步移除已加载列表，避免 loaded_plugins 残留引用
                    plugin_manager.remove_loaded_plugin(plugin_name)
                    # takeItem 的所有权转给调用方：显式接收并删除，避免对象泄漏
                    removed_item = self.plugin_list.takeItem(self.plugin_list.row(item))
                    if removed_item is not None:
                        del removed_item
                    QMessageBox.information(self, self.lang_mgr.t('messages','success', default='成功'), self.lang_mgr.t('messages','plugin_deleted', plugin=plugin_name, default=f'插件 {plugin_name} 已删除'))
                    logging.info(f"插件 {plugin_name} 已删除")
                except Exception as e:
                    QMessageBox.critical(self, self.lang_mgr.t('messages','error', default='错误'), self.lang_mgr.t('messages','plugin_delete_failed', error=str(e), default=f'删除插件失败: {str(e)}'))
                    logging.error(f"删除插件 {plugin_name} 失败: {str(e)}")
