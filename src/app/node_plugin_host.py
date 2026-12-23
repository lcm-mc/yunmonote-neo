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

"""
Node.js 插件宿主（Python 侧）。

负责启动 node 子进程，并以「JSON 行协议」与之通信，为 Node.js 插件提供：
  - GUI 控件桥：在主窗口的插件面板中创建 / 操控 PySide6 控件。
  - 编辑器访问：读取 / 写入当前编辑器内容。
  - 外部 Python 库桥：pyImport / pyGetAttr / pyCall，让插件调用任意已安装的
    Python 库（numpy、openpyxl、requests……）。
  - Node.js 扩展：插件内原生 require（node 内置模块 / npm 依赖）天然可用。

线程模型：宿主通过 Qt QProcess 运行，所有信号都在 Qt 主线程触发，
因此可以在回调中安全地创建 / 操作控件。
"""

import json
import logging
import os
import shutil
import sys
import threading

# Qt 依赖延迟导入：模块在无 Qt 运行时（例如插件管理器只做权限扫描）也应可导入。
try:  # pragma: no cover - 取决于运行环境
    from PySide6.QtCore import QObject, QProcess, QProcessEnvironment
    from PySide6.QtWidgets import (
        QPushButton, QLabel, QLineEdit, QPlainTextEdit,
        QCheckBox, QComboBox, QSpinBox, QListWidget, QTextEdit,
    )
    _QT_IMPORT_ERROR = None
except ImportError as _exc:  # pragma: no cover
    QObject = object
    QProcess = None
    QProcessEnvironment = None
    QPushButton = QLabel = QLineEdit = QPlainTextEdit = None
    QCheckBox = QComboBox = QSpinBox = QListWidget = QTextEdit = None
    _QT_IMPORT_ERROR = _exc

logger = logging.getLogger(__name__)


# 允许 Plugins 创建的控件类型白名单（映射到 Qt 类）。
WIDGET_TYPES = {
    'QLabel': QLabel,
    'QPushButton': QPushButton,
    'QLineEdit': QLineEdit,
    'QPlainTextEdit': QPlainTextEdit,
    'QTextEdit': QTextEdit,
    'QCheckBox': QCheckBox,
    'QComboBox': QComboBox,
    'QSpinBox': QSpinBox,
    'QListWidget': QListWidget,
}


# ---------------------------------------------------------------------------
# 权限模型（声明式授权）
# ---------------------------------------------------------------------------
# 受支持的权限名。插件必须在文件头部用 `@permission <name>` 声明所需权限，
# 未声明的受保护方法会被拒绝（返回明确错误），其余基础方法无需任何权限。
VALID_PERMISSIONS = {
    'config',      # 读取 / 写入应用配置、会话信息
    'clipboard',   # 读写系统剪贴板
    'open',        # 打开外部文件 / URL
    'env',         # 读取环境变量
    'exec',        # 执行外部命令（高风险）
    'filesystem',  # 文件系统增强（列目录、二进制读写、追加写等）
    'ui',          # 集成对话框（文件打开/保存/输入）与状态栏消息
}

# 每个受保护方法 -> 所需权限 的映射。
# 不在映射里的方法（编辑器基础读写、控件管理、pyImport 等）对任何插件开放，
# 保持与现有 README「只执行可信插件」的定位一致，同时让真正的高权限操作需要显式授权。
_METHOD_PERMISSIONS = {
    # 会话 / 配置
    'getConfig': 'config',
    'setConfig': 'config',
    'getRecentFiles': 'config',
    'getCurrentFileFormat': None,  # 只读、无害信息，无需独立权限
    'getAppTitle': None,                #别吵我在思考
    # 编辑器增强（无需额外权限，视为基础编辑能力）
    'setSelection': None,
    'getSelection': None,
    'insertTextAt': None,
    'getCharacterCount': None,
    'getDocumentModified': None,
    'setDocumentModified': None,
    # 系统能力
    'clipboardRead': 'clipboard',
    'clipboardWrite': 'clipboard',
    'openUrl': 'open',
    'openFile': 'open',
    'getEnv': 'env',
    'execCommand': 'exec',
    # 文件系统增强
    'listDir': 'filesystem',
    'pathExists': 'filesystem',
    'appendFile': 'filesystem',
    'readFileBinary': 'filesystem',
    'writeFileBinary': 'filesystem',
    'moveFile': 'filesystem',
    'removeFile': 'filesystem',
    'readFile': 'filesystem',
    'writeFile': 'filesystem',                      # awa
                                                    #你知道吗这个项目的代码量至少在15K以上
    # UI 增强
    'openFileDialog': 'ui',
    'saveFileDialog': 'ui',
    'inputDialog': 'ui',
    'showStatusMessage': 'ui',
    'showAlert': 'ui',
    'showMessage': 'ui',
    # Python 库桥（可导入任意模块/执行任意代码，等同 exec 级别风险）
    'pyImport': 'exec',
    'pyGetAttr': 'exec',
    'pyCall': 'exec',
    'pyGetAttrPath': 'exec',
    'pyResolvePath': 'exec',
    'pyResolvePathCall': 'exec',
    'pyExecute': 'exec',
    # 其余基础方法（编辑器读写 / 控件桥 / 日志等）显式声明为无需权限，
    # 便于在插件管理器中按方法来源推导所需权限。
    'log': None,
    'pluginReady': None,
    'subscribeEvent': None,
    'pluginFinish': None,
    'getEditorText': None,
    'setEditorText': None,
    'getSelectedText': None,
    'replaceSelectedText': None,
    'insertText': None,
    'getEditorPath': None,
    'getCursorPosition': None,
    'setCursorPosition': None,
    'getBlockCount': None,
    'getLineText': None,
    'getWindowTitle': None,
    'setWindowTitle': None,
    'getSystemInfo': None,
    'getPluginInfo': None,
    'getLanguage': None,
    'createWidget': None,
    'setWidgetText': None,
    'getWidgetText': None,
    'setWidgetProperty': None,
    'getWidgetProperty': None,
    'addToLayout': None,
    'clearPluginPanel': None,
    'setWidgetItems': None,
    'getWidgetCurrentIndex': None,
    'setWidgetCurrentIndex': None,
    'getWidgetCurrentItemText': None,
    'setWidgetChecked': None,
    'getWidgetChecked': None,
    'pyRelease': None,
}


# 高风险权限：运行前需要二次确认（可执行外部命令 / 读写本地文件 / 打开外部资源）。
HIGH_RISK_PERMISSIONS = frozenset({'exec', 'filesystem', 'open'})


def parse_permissions(plugin_path):
    """解析插件文件头部 `@permission` 声明所需的权限（不依赖 Qt）。"""
    granted = set()
    try:
        with open(plugin_path, 'r', encoding='utf-8', errors='replace') as f:
            head = f.read(8192)  # 只读文件头部，足够覆盖声明
    except Exception as e:
        logger.warning('读取插件权限声明失败 %s: %s', plugin_path, e)
        return granted

    import re as _re
    _perm_re = _re.compile(
        r'(?m)^[ \t]*(?:(?://|#|/\*|\*|<!--)[ \t]*)?@permission[ \t]+([A-Za-z_][\w]*)'
    )
    for m in _perm_re.finditer(head):
        name = m.group(1)
        if name in VALID_PERMISSIONS:
            granted.add(name)
        else:
            logger.warning('插件声明了未支持的权限，已忽略: %s (%s)', name, plugin_path)
    if granted:
        logger.info('插件已声明权限: %s (%s)', sorted(granted), plugin_path)
    return granted


def _ui_t(*keys, default=None, **kwargs):
    """便捷获取当前语言的 UI 文案翻译（找不到时回退到 default）。"""
    try:
        from language_manager import get_language_manager
        return get_language_manager().t(*keys, default=default, **kwargs)
    except Exception:
        return default if default is not None else '.'.join(keys)


def _short_permission(perm):
    """返回权限的显示名（缺失时回退为权限名本身）。"""
    return _ui_t('plugins', 'perm_' + str(perm), default=str(perm))


def infer_permissions_from_source(source):
    """仅根据源码文本推导插件需要的权限（不依赖 Qt，可供插件管理器单独使用）。"""
    needed = set()
    if not source:
        return needed
    import re as _re
    for m in _re.finditer(r'yunmo\.([A-Za-z_]\w*)\s*\(', source):
        perm = _METHOD_PERMISSIONS.get(m.group(1))
        if perm:
            needed.add(perm)
    return needed


def _locate_node():
    """查找 node 可执行文件。返回节点命令（可能带路径）或 None。"""
    # Windows 上优先 node.exe：同时存在 node（sh 脚本）与 node.exe 时，
    # 直接起 node（无扩展名）会走 ShellExecute 失败，因此先探测 .exe。
    if os.name == 'nt':
        node_exe = shutil.which('node.exe')
        if node_exe:
            return node_exe
    node = shutil.which('node')
    if node:
        return node
    # 常见安装路径兜底
    for candidate in (
        os.path.join(os.environ.get('ProgramFiles', r'C:\Program Files'), 'nodejs', 'node.exe'),
        os.path.join(os.environ.get('ProgramFiles(x86)', r'C:\Program Files (x86)'), 'nodejs', 'node.exe'),
    ):
        if os.path.exists(candidate):
            return candidate
    return None


class _PyObjRegistry:
    """保存 Python 对象句柄 <-> 对象 的映射。"""

    def __init__(self):
        self._objs = {}
        self._next = 1
        self._lock = threading.Lock()

    def store(self, obj):
        with self._lock:
            handle = self._next
            self._next += 1
            self._objs[handle] = obj
            return handle

    def get(self, handle):
        with self._lock:
            return self._objs.get(handle)

    def release(self, handle):
        """释放由 handle 引用的对象。返回 True 表示该句柄原本存在。"""
        with self._lock:
            try:
                del self._objs[handle]
                return True
            except KeyError:
                return False

    def clear(self):
        """清空所有已注册的对象。"""
        with self._lock:
            self._objs.clear()      #何意味

    def __len__(self):
        with self._lock:
            return len(self._objs)


class NodePluginHost(QObject):
    """一个 Node.js 插件的宿主。通过 QProcess 驱动 node。"""

    def __init__(self, controller, plugin_path, parent=None):
        """
        Args:
            controller: 提供 GUI / 编辑器能力的控制对象，需实现
                add_plugin_widget(widget)、get_editor_text()、set_editor_text(text)、
                get_editor_path()、insert_text(text)、replace_selected_text(text)、
                get_selected_text()。
            plugin_path: 插件 .js/.mjs 文件的绝对路径。
        """
        super().__init__(parent)
        self.controller = controller
        self.plugin_path = os.path.abspath(plugin_path)
        self.proc = QProcess(self)
        self.proc.setProcessChannelMode(QProcess.ProcessChannelMode.SeparateChannels)
        self.proc.readyReadStandardOutput.connect(self._on_stdout)
        self.proc.readyReadStandardError.connect(self._on_stderr)
        self.proc.finished.connect(self._on_finished)
        self.proc.errorOccurred.connect(self._on_error)
        self._line_buffer = b''
        self._widgets = {}          # handle(int) -> Qt widget
        self._next_handle = 1       # 控件句柄用单调递增计数，避免 id() 复用
        self._py = _PyObjRegistry()
        self._on_finish_cb = None
        self._on_started_cb = None
        self._started = False
        self._finish_reported = False
        # 是否为「主动关闭」（stop/close 触发）：若是，忽略随后的 Crashed/Killed
        # 错误信号，避免日志里出现误导性的「Node 进程错误」。
        self._stopping = False
        # 授权权限集：从插件文件头部的 @permission 声明解析而来。
        self._permissions = parse_permissions(self.plugin_path)

    # -- 启动 / 停止 -------------------------------------------------------
    def start(self, on_finish=None, on_started=None):
        """启动 node 子进程，加载插件。"""
        self._on_finish_cb = on_finish
        self._on_started_cb = on_started
        node = _locate_node()
        if not node:
            self._fail(_ui_t(
                'messages', 'node_not_found',
                default='未找到 Node.js：请安装 Node.js 并加入 PATH 后重试。'))
            return

        api = os.path.join(os.path.dirname(__file__), '..', 'node_api.js')
        api = os.path.abspath(api)

        # 便于 Node 侧解析的 _SOURCE_DIR / NODE_PATH
        plugin_dir = os.path.dirname(self.plugin_path)
        env = QProcessEnvironment.systemEnvironment()
        env_path = env.value('NODE_PATH', '')
        parts = env_path.split(os.pathsep) if env_path else []
        if plugin_dir not in parts:
            parts.append(plugin_dir)
        env.insert('NODE_PATH', os.pathsep.join(parts))
        env.insert('YUNMO_PLUGIN_PATH', self.plugin_path)
        self.proc.setProcessEnvironment(env)

        args = ['-r', api, self.plugin_path]
        logger.info("启动 Node 插件: node %s", ' '.join(repr(a) for a in args))
        self.proc.start(node, args)
        if not self.proc.waitForStarted(5000):              #0v0
            self._fail(_ui_t('messages', 'node_start_timeout',          #qwq
                             default='Node.js 启动失败（超时）。'))      #awa
            return
        self._started = True
        if self._on_started_cb:
            try:
                self._on_started_cb()
            except Exception:
                logger.exception("插件启动回调执行失败")

    def stop(self):
        """停止插件进程并释放桥接资源。

        优先请求 Node 侧优雅退出（写一条 shutdown 控制消息），若进程没有在
        短时间内正常结束，再退回 terminate()/kill()，避免直接强杀触发
        ProcessError.Crashed。
        """
        if self._stopping:
            return
        self._stopping = True
        try:
            if self.proc.state() != QProcess.ProcessState.NotRunning:
                # 先请 Node 侧正常退出（node_api.js 已支持 shutdown 消息）
                try:
                    self._send_control({'type': 'shutdown', 'id': 0})
                except Exception:
                    logger.exception("发送优雅关闭消息失败")
                # 给 Node 一点时间在 stdout 排空后自行 exit(0)
                if not self.proc.waitForFinished(1500):
                    self.proc.terminate()
                    if not self.proc.waitForFinished(2000):
                        self.proc.kill()
        except Exception as e:
            logger.exception("停止 Node 插件失败: %s", e)
        finally:
            # 释放已注册的 Python 对象引用，回收内存
            self._py.clear()
            self._widgets.clear()
            self._line_buffer = b''

    def remove_widgets(self):
        """移除本宿主添加到插件面板上的全部控件（销毁）。"""
        for w in list(self._widgets.values()):
            try:
                w.setParent(None)
                w.deleteLater()
            except Exception:
                logger.exception("移除插件控件失败")
        self._widgets.clear()

    def _send_control(self, msg):
        """向 node 写一条不经过 rpc 请求/响应的控制消息。"""
        try:
            if self.proc.state() == QProcess.ProcessState.NotRunning:
                return
            payload = (json.dumps(msg, ensure_ascii=False) + '\n').encode('utf-8')
            self.proc.write(payload)
        except Exception as e:
            logger.debug("写入控制消息失败: %s", e)

    def is_running(self):
        return self.proc.state() != QProcess.ProcessState.NotRunning

    def set_on_finish(self, cb):
        """设置插件结束时的回调 cb(success: bool, output: str, started: bool)。

        started 为 False 表示宿主在启动阶段就失败（Node 未找到 / 启动超时），
        这类错误应以非阻塞状态栏提示为主，而不是弹出「执行失败」消息框。
        """
        self._on_finish_cb = cb

    def set_on_started(self, cb):
        """设置插件进程成功启动后的回调 cb()。"""
        self._on_started_cb = cb

    def plugin_name(self):
        """返回插件文件名（不含路径）。"""
        return os.path.basename(self.plugin_path)

    # -- 内部：错误处理 ----------------------------------------------------
    def _fail(self, message):
        logger.error("Node 插件失败: %s", message)
        self._report_finish(False, message)
        self.stop()

    # -- stdio -------------------------------------------------------------
    _MAX_LINE_BUFFER = 4 * 1024 * 1024  # 单条输出上限：超过视为失控，丢弃

    def _on_stdout(self):
        data = bytes(self.proc.readAllStandardOutput())
        self._line_buffer += data
        # 防止插件持续输出无换行数据导致内存无限增长（DoS）
        if len(self._line_buffer) > self._MAX_LINE_BUFFER:
            logger.warning("Node 插件单条输出超过 %d 字节，已丢弃", self._MAX_LINE_BUFFER)
            self._line_buffer = b''
            return
        *lines, self._line_buffer = self._line_buffer.split(b'\n')
        for line in lines:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line.decode('utf-8', 'replace'))
            except Exception:
                continue
            self._dispatch(msg)

    def _on_stderr(self):
        """排空 node 的 stderr，避免缓冲区填满导致插件阻塞；内容记入日志。"""
        try:
            data = bytes(self.proc.readAllStandardError())
            text = data.decode('utf-8', 'replace').strip()
            if text:
                logger.info("[Node插件 stderr] %s", text)
        except Exception as e:
            logger.exception("读取 Node stderr 失败: %s", e)

    def _send(self, msg):
        """向 node 写一行 JSON 响应（QProcess 自带写缓冲，无需阻塞等待）。"""
        try:
            if self.proc.state() == QProcess.ProcessState.NotRunning:
                return
            payload = (json.dumps(msg, ensure_ascii=False) + '\n').encode('utf-8')
            self.proc.write(payload)
        except Exception as e:
            logger.exception("写入 Node 响应失败: %s", e)

    def _reply(self, req_id, ok, result=None, error=None):
        self._send({'type': 'response', 'id': req_id, 'ok': ok,
                    'result': result, 'error': error})

    # -- 分发 --------------------------------------------------------------
    def _dispatch(self, msg):
        # 校验 msg 为 dict 且 method 为字符串，避免非 dict/非字符串 method 抛异常中断消息处理
        if not isinstance(msg, dict):
            logger.warning("收到非 JSON 对象的插件消息，已忽略: %r", msg)
            return
        if msg.get('type') != 'request':
            return
        method = msg.get('method')
        if not isinstance(method, str):
            logger.warning("插件方法名非法，已忽略: %r", method)
            return
        params = msg.get('params') or {}
        req_id = msg.get('id')
        # 权限校验：受保护的方法必须先由插件在头部声明对应权限
        required = _METHOD_PERMISSIONS.get(method)
        if required is not None and required not in self._permissions:
            logging.warning("插件方法 %s 需要权限 '%s'，但插件未声明（%s）",
                            method, required, self.plugin_path)
            self._reply(req_id, False, error='missing permission: %s (插件需在文件头部声明 @permission %s)' % (method, required))
            return
        handler = getattr(self, '_m_' + method, None)
        if handler is None:
            self._reply(req_id, False, error='unknown method: %s' % method)
            return
        try:
            result = handler(params)
            self._reply(req_id, True, result=self._sanitize(result))
        except Exception as e:
            logger.exception("插件方法 %s 执行失败", method)
            self._reply(req_id, False, error='%s: %s' % (type(e).__name__, e))

    @staticmethod
    def _sanitize(value, depth=0):
        """将返回值转换为可 JSON 序列化的形式。"""
        if depth > 5:
            return str(value)
        # numpy 等库的标量（np.int64 / np.float32 / np.bool_ 等）
        item = getattr(value, 'item', None)
        if item is not None and not isinstance(value, (list, tuple, dict)):
            try:
                inner = item()
                if isinstance(inner, (str, int, float, bool)) or inner is None:
                    return inner
            except Exception:
                pass
        if value is None or isinstance(value, (str, int, float, bool)):
            if isinstance(value, float) and value != value:  # NaN
                return None
            return value
        if isinstance(value, (list, tuple)):
            return [NodePluginHost._sanitize(v, depth + 1) for v in value]
        if isinstance(value, dict):
            return {str(k): NodePluginHost._sanitize(v, depth + 1) for k, v in value.items()}
        return str(value)

    # -- 方法实现 ----------------------------------------------------------
    def _m_log(self, params):
        logger.info("[Node插件] %s", params.get('text', ''))
        return True

    def _m_showMessage(self, params):
        from PySide6.QtWidgets import QMessageBox
        level = params.get('level', 'info')
        title = params.get('title', 'Yunmo Note')
        text = params.get('text', '')
        parent = self.controller.get_parent_widget() if hasattr(self.controller, 'get_parent_widget') else None
        level_map = {
            'info': QMessageBox.Icon.Information,
            'warning': QMessageBox.Icon.Warning,
            'question': QMessageBox.Icon.Question,
            'critical': QMessageBox.Icon.Critical,
        }
        icon = level_map.get(level, QMessageBox.Icon.Information)
        box = QMessageBox(parent)
        box.setIcon(icon)
        box.setWindowTitle(str(title))
        box.setText(str(text))
        return box.exec() == QMessageBox.StandardButton.Ok

    def _m_pluginReady(self, params):
        logger.info("Node 插件已就绪: %s", self.plugin_path)
        return True

    def _m_subscribeEvent(self, params):
        return True

    def _m_pluginFinish(self, params):
        logger.info("Node 插件主动结束: %s", params.get('result'))
        self._report_finish(True, str(params.get('result', '')))
        self.stop()
        return True

    # -- 编辑器 ------------------------------------------------------------
    def _m_getEditorText(self, params):
        return self.controller.get_editor_text()

    def _m_setEditorText(self, params):
        self.controller.set_editor_text(params.get('text', ''))
        return True

    def _m_getSelectedText(self, params):
        return self.controller.get_selected_text()

    def _m_replaceSelectedText(self, params):
        self.controller.replace_selected_text(params.get('text', ''))
        return True

    def _m_insertText(self, params):
        self.controller.insert_text(params.get('text', ''))
        return True

    def _m_getEditorPath(self, params):
        return self.controller.get_editor_path()

    def _m_getCursorPosition(self, params):
        fn = getattr(self.controller, 'get_cursor_position', None)
        if fn is None:
            return {'block': 0, 'column': 0}
        block, column = fn()
        return {'block': block, 'column': column}

    def _m_setCursorPosition(self, params):
        fn = getattr(self.controller, 'set_cursor_position', None)
        if fn is None:
            return False
        fn(params.get('block', 0), params.get('column', 0))
        return True

    def _m_getBlockCount(self, params):
        fn = getattr(self.controller, 'get_block_count', None)
        if fn is None:
            return 0
        return fn()

    def _m_getLineText(self, params):
        fn = getattr(self.controller, 'get_line_text', None)
        if fn is None:
            return ''
        return fn(params.get('line', 0))

    # -- 编辑器增强 --------------------------------------------------------
    def _m_setSelection(self, params):
        """把 [start, end) 设为选区。"""
        fn = getattr(self.controller, 'set_selection', None)
        if fn is None:
            return False
        fn(int(params.get('start', 0)), int(params.get('end', 0)))
        return True

    def _m_getSelection(self, params):
        """返回当前选区 {start, end, text}。"""
        fn = getattr(self.controller, 'get_selection', None)
        if fn is None:
            return {'start': 0, 'end': 0, 'text': ''}
        start, end, text = fn()
        return {'start': start, 'end': end, 'text': text}

    def _m_insertTextAt(self, params):
        fn = getattr(self.controller, 'insert_text_at', None)
        if fn is None:
            return False
        fn(int(params.get('position', -1)), params.get('text', ''))
        return True

    def _m_getCharacterCount(self, params):
        fn = getattr(self.controller, 'get_character_count', None)
        if fn is None:
            return 0
        return fn()

    def _m_getDocumentModified(self, params):
        fn = getattr(self.controller, 'get_document_modified', None)
        if fn is None:
            return False
        return fn()

    def _m_setDocumentModified(self, params):
        fn = getattr(self.controller, 'set_document_modified', None)
        if fn is None:
            return False
        return fn(bool(params.get('modified', False)))

    # -- 会话 / 配置 -------------------------------------------------------
    def _m_getConfig(self, params):
        from .config_manager import config_manager
        key = params.get('key')
        if not key:
            return dict(config_manager.config) if hasattr(config_manager, 'config') else {}
        return config_manager.get(str(key))

    def _m_setConfig(self, params):
        from .config_manager import config_manager
        key = params.get('key')
        if not key:
            raise ValueError('缺少配置键')
        return config_manager.set(str(key), params.get('value'))

    def _m_getRecentFiles(self, params):
        from .config_manager import config_manager
        return config_manager.get_recent_files()

    def _m_getCurrentFileFormat(self, params):
        fn = getattr(self.controller, 'get_current_file_format', None)
        if fn is None:
            return ''
        return fn()

    def _m_getAppTitle(self, params):
        w = self._get_main_window()
        from PySide6.QtWidgets import QWidget
        return w.windowTitle() if isinstance(w, QWidget) else ''

    # -- 控件桥 ------------------------------------------------------------
    def _m_createWidget(self, params):
        wtype = params.get('type')
        cls = WIDGET_TYPES.get(wtype)
        if cls is None:
            raise ValueError('不支持的控件类型: %s' % wtype)
        props = params.get('props') or {}
        widget = cls()
        self._apply_widget_props(widget, props)

        # 绑定常见交互信号转发为事件：
        #   QPushButton / QCheckBox -> clicked;  QCheckBox 还可 toggled;
        #   QComboBox / QListWidget -> currentIndexChanged;  QLineEdit / QTextEdit 等 -> textChanged
        # 控件句柄用单调递增计数而非 id(widget)：对象释放后 id 可能被复用，
        # 陈旧句柄若指向新对象会被误操作。
        base = self._next_handle
        self._next_handle += 1
        if wtype in ('QPushButton', 'QCheckBox'):
            self._bind_widget_event(widget, 'clicked', 'click_' + str(base))
        if wtype == 'QCheckBox':
            self._bind_widget_event(widget, 'toggled', 'toggled_' + str(base))
        if wtype in ('QComboBox', 'QListWidget'):
            self._bind_widget_event(widget, 'currentIndexChanged', 'switch_' + str(base))
        if wtype in ('QLineEdit', 'QListWidget'):
            self._bind_widget_event(widget, 'textChanged', 'change_' + str(base))

        self._widgets[base] = widget
        return base

    def _apply_widget_props(self, widget, props):
        # 仅白名单：text / placeholder / checked
        if 'text' in props and hasattr(widget, 'setText'):
            try:
                widget.setText(str(props['text']))
            except Exception:
                pass
        if 'placeholder' in props and hasattr(widget, 'setPlaceholderText'):
            try:
                widget.setPlaceholderText(str(props['placeholder']))
            except Exception:
                pass
        if 'checked' in props and hasattr(widget, 'setChecked'):
            try:
                widget.setChecked(bool(props['checked']))
            except Exception:
                pass

    def _bind_widget_event(self, widget, qt_signal, event_name):
        """把控件的 Qt 信号转发为发送给 Node 的桥事件。"""
        try:
            signal = getattr(widget, qt_signal)
            signal.connect(lambda *a, **k: self._emit_event(event_name))
        except Exception as e:
            logger.exception("绑定控件事件失败: %s", e)

    def _emit_event(self, event_name):
        # 向 Node 推送事件，让插件端的 yunmo.on(event_name) 处理
        self._send({'type': 'event', 'name': event_name, 'data': {}})

    def _m_setWidgetText(self, params):
        w = self._widgets.get(params.get('handle'))
        if w is None:
            raise ValueError('无效控件句柄')
        try:
            w.setText(str(params.get('text', '')))
        except Exception:
            w.setPlainText(str(params.get('text', '')))
        return True

    def _m_getWidgetText(self, params):
        w = self._widgets.get(params.get('handle'))
        if w is None:
            raise ValueError('无效控件句柄')
        try:
            return w.text()
        except Exception:
            return w.toPlainText()

    def _m_setWidgetProperty(self, params):
        w = self._widgets.get(params.get('handle'))
        if w is None:
            raise ValueError('无效控件句柄')
        prop = params.get('prop')
        value = params.get('value')
        if prop == 'enabled':
            w.setEnabled(bool(value))
        elif prop == 'visible':
            w.setVisible(bool(value))
        elif prop == 'tooltip':
            w.setToolTip(str(value))
        elif prop == 'checkable':
            setter = getattr(w, 'setCheckable', None)
            if callable(setter):
                setter(bool(value))
            else:
                raise ValueError('该控件不支持 checkable')
        else:
            setter = getattr(w, 'set' + prop.capitalize(), None)
            if callable(setter):
                setter(self._coerce_prop_value(setter, value))
            else:
                raise ValueError('不支持的属性: %s' % prop)
        return True

    @staticmethod
    def _coerce_prop_value(setter, value):
        """根据 setter 签名对值做粗略类型转换，避免 QSpinBox.setValue 期待 int 等情况。"""
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)):
            return value
        return str(value)

    def _m_addToLayout(self, params):
        w = self._widgets.get(params.get('handle'))
        if w is None:
            raise ValueError('无效控件句柄')
        index = params.get('index')
        try:
            index = int(index) if index is not None else None
        except (TypeError, ValueError):
            index = None
        fn = getattr(self.controller, 'add_plugin_widget', None)
        if fn is None:
            return False
        try:
            fn(w, index)
        except TypeError:
            # 兼容旧控制器签名 add_plugin_widget(widget)
            fn(w)
        return True

    def _m_clearPluginPanel(self, params):
        fn = getattr(self.controller, 'clear_plugin_panel', None)
        if fn is None:
            return False
        # 清掉面板里本宿主创建的所有控件（用 remove_widgets 做 setParent(None)+deleteLater，
        # 避免只 setParent(None) 导致 C++ 对象泄漏）
        self.remove_widgets()
        fn()
        return True

    @staticmethod
    def _as_combo_or_list(w):
        from PySide6.QtWidgets import QComboBox, QListWidget
        return w if isinstance(w, (QComboBox, QListWidget)) else None

    def _m_setWidgetItems(self, params):
        w = self._widgets.get(params.get('handle'))
        target = self._as_combo_or_list(w)
        if target is None:
            raise ValueError('该控件不支持设置条目')
        items = params.get('items') or []
        from PySide6.QtWidgets import QComboBox
        if isinstance(target, QComboBox):
            target.clear()
            target.addItems([str(i) for i in items])
        else:
            target.clear()
            target.addItems([str(i) for i in items])
        return True

    def _m_getWidgetCurrentIndex(self, params):
        w = self._as_combo_or_list(self._widgets.get(params.get('handle')))
        if w is None:
            raise ValueError('该控件不支持索引')
        return w.currentRow() if hasattr(w, 'currentRow') else w.currentIndex()

    def _m_setWidgetCurrentIndex(self, params):
        w = self._as_combo_or_list(self._widgets.get(params.get('handle')))
        if w is None:
            raise ValueError('该控件不支持索引')
        idx = params.get('index', 0)
        if hasattr(w, 'setCurrentRow'):
            w.setCurrentRow(int(idx))
        else:
            w.setCurrentIndex(int(idx))
        return True

    def _m_getWidgetCurrentItemText(self, params):
        w = self._as_combo_or_list(self._widgets.get(params.get('handle')))
        if w is None:
            raise ValueError('该控件不支持条目')
        return w.currentText()

    def _m_getWidgetProperty(self, params):
        w = self._widgets.get(params.get('handle'))
        if w is None:
            raise ValueError('无效控件句柄')
        prop = params.get('prop')
        if prop == 'enabled':
            return w.isEnabled()
        if prop == 'visible':
            return w.isVisible()
        if prop == 'tooltip':
            return w.toolTip()
        # 属性读取白名单：避免 getattr(w, prop) 无白名单导致插件触发
        # deleteLater/close 等任意无参方法。
        _allowed_get_props = {'text', 'value', 'currentText', 'currentIndex',
                              'currentRow', 'placeholderText', 'checkable',
                              'checked', 'readOnly'}
        if prop not in _allowed_get_props:
            raise ValueError('不支持的属性: %s' % prop)
        # 布尔型属性走 is<Prop>() 约定，其余走同名属性/无参方法
        getter = getattr(w, 'is' + prop.capitalize(), None)
        if callable(getter):
            return getter()
        attr = getattr(w, prop, None)
        if callable(attr):
            return attr()
        if attr is not None:
            return attr
        raise ValueError('不支持的属性: %s' % prop)

    def _m_setWidgetChecked(self, params):
        w = self._widgets.get(params.get('handle'))
        if w is None:
            raise ValueError('无效控件句柄')
        from PySide6.QtWidgets import QCheckBox
        if not isinstance(w, QCheckBox):
            raise ValueError('该控件不支持选中状态')
        w.setChecked(bool(params.get('checked')))
        return True

    def _m_getWidgetChecked(self, params):
        w = self._widgets.get(params.get('handle'))
        if w is None:
            raise ValueError('无效控件句柄')
        from PySide6.QtWidgets import QCheckBox
        if not isinstance(w, QCheckBox):
            return False
        return w.isChecked()

    # -- 系统 / 插件环境信息 -------------------------------------------------
    def _m_getSystemInfo(self, params):
        import platform
        info = {
            'platform': platform.system(),
            'release': platform.release(),
            'version': platform.version(),
            'machine': platform.machine(),
            'python_version': platform.python_version(),
            'python_exe': sys.executable or '',
            'arch': platform.machine(),
            'cwd': os.getcwd(),
        }
        try:
            info['node_pid'] = self.proc.processId() if self.proc.state() != QProcess.ProcessState.NotRunning else None
        except Exception:
            info['node_pid'] = None
        return info

    def _m_getPluginInfo(self, params):
        return {
            'plugin_path': self.plugin_path,
            'plugin_name': os.path.basename(self.plugin_path),
            'plugin_dir': os.path.dirname(self.plugin_path),
            'node_api': os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'node_api.js')),
        }

    def _m_getLanguage(self, params):
        """返回当前 UI 语言代码（若控制器可提供）。"""
        fn = getattr(self.controller, 'get_language_code', None)
        if fn is None:
            return getattr(self.controller, 'lang_code', '') or ''
        return fn()

    # -- 系统能力（受权限保护） ---------------------------------------------
    def _m_clipboardRead(self, params):
        from PySide6.QtWidgets import QApplication
        cb = QApplication.clipboard()
        return cb.text() if cb else ''

    def _m_clipboardWrite(self, params):
        from PySide6.QtWidgets import QApplication
        cb = QApplication.clipboard()
        if cb:
            cb.setText(str(params.get('text', '')))
        return True

    def _m_openUrl(self, params):
        import webbrowser
        url = params.get('url', '')
        if not url:
            raise ValueError('缺少 url')
        webbrowser.open(url)
        return True

    @staticmethod
    def _spawn(cmd):
        """启动外部程序并后台回收，避免长驻进程中累积僵尸进程。"""
        import subprocess
        import threading as _threading
        kwargs = {'close_fds': True}
        if os.name == 'posix':
            kwargs['start_new_session'] = True
        proc = subprocess.Popen(cmd, **kwargs)
        _threading.Thread(target=proc.wait, daemon=True).start()

    def _m_openFile(self, params):
        """用系统默认程序打开文件 / 目录；也可用 params.app 指定程序。"""
        path = params.get('path', '')
        if not path:
            raise ValueError('缺少 path')
        if not os.path.exists(path):
            raise FileNotFoundError('路径不存在: %s' % path)
        app = params.get('app')
        if app:
            self._spawn([str(app), path])
        else:
            if sys.platform.startswith('win'):
                os.startfile(path)  # noqa
            elif sys.platform == 'darwin':
                self._spawn(['open', path])
            else:
                self._spawn(['xdg-open', path])
        return True

    _SENSITIVE_ENV_SUBSTRINGS = (
        'token', 'secret', 'password', 'passwd', 'credential', 'private_key',
        'access_key', 'api_key', 'apikey', 'auth',
    )

    @classmethod
    def _filtered_env(cls):
        """返回过滤掉敏感键后的环境变量副本。"""
        out = {}
        for k, v in os.environ.items():
            lk = k.lower()
            if any(s in lk for s in cls._SENSITIVE_ENV_SUBSTRINGS):
                continue
            out[k] = v
        return out

    def _m_getEnv(self, params):
        name = params.get('name')
        if name is None:
            # 返回全部环境变量前过滤 token/密钥等敏感信息，避免泄露
            return self._filtered_env()
        return os.environ.get(str(name))

    def _m_execCommand(self, params):
        """执行外部命令并返回 {code, stdout, stderr}。仅接受 params.args（list），
        不经 shell 解析，防止命令注入。
        """
        import subprocess
        args = params.get('args') or []
        cmd = params.get('cmd')
        timeout = params.get('timeout', 30)
        capture = bool(params.get('capture', True))
        if cmd and not args:
            # 不再支持经 shell 解析的命令字符串，防止命令注入；仅接受 args 列表
            raise ValueError('execCommand 仅支持 args 列表形式（不接受 cmd 字符串，防止命令注入）')
        if not args:
            raise ValueError('缺少 args')
        try:
            p = subprocess.run([str(a) for a in args], capture_output=capture,
                               text=True, timeout=timeout, close_fds=True)
            return {
                'code': p.returncode,
                'stdout': p.stdout if capture else '',
                'stderr': p.stderr if capture else '',
            }
        except subprocess.TimeoutExpired as e:
            raise TimeoutError('命令执行超时: %s' % e)

    # -- 文件系统增强（受权限保护） -----------------------------------------
    def _m_listDir(self, params):
        path = params.get('path', '.')
        if not os.path.isdir(path):
            raise FileNotFoundError('目录不存在: %s' % path)
        entries = []
        for name in os.listdir(path):
            full = os.path.join(path, name)
            entries.append({
                'name': name,
                'path': full,
                'is_dir': os.path.isdir(full),
                'size': os.path.getsize(full) if os.path.isfile(full) else None,
            })
        return entries

    def _m_pathExists(self, params):
        return os.path.exists(str(params.get('path', '')))

    def _m_appendFile(self, params):
        path = params.get('path', '')
        if not path:
            raise ValueError('缺少 path')
        with open(path, 'a', encoding='utf-8') as f:
            f.write(params.get('content', ''))
        return True

    def _m_readFileBinary(self, params):
        path = params.get('path', '')
        if not path:
            raise ValueError('缺少 path')
        with open(path, 'rb') as f:
            data = f.read()
        import base64
        return {'base64': base64.b64encode(data).decode('ascii')}

    def _m_writeFileBinary(self, params):
        import base64
        path = params.get('path', '')
        data = params.get('base64') or params.get('content')
        if not path:
            raise ValueError('缺少 path')
        if data is None:
            raise ValueError('缺少 base64 内容')
        try:
            raw = base64.b64decode(str(data))
        except Exception as e:
            raise ValueError('base64 解码失败: %s' % e)
        with open(path, 'wb') as f:
            f.write(raw)
        return True

    def _m_moveFile(self, params):
        src = params.get('src')
        dst = params.get('dst')
        if not src or not dst:
            raise ValueError('缺少 src/dst')
        import shutil
        shutil.move(src, dst)
        return True

    def _m_removeFile(self, params):
        path = params.get('path', '')
        if not path:
            raise ValueError('缺少 path')
        if os.path.isdir(path):
            import shutil
            shutil.rmtree(path, ignore_errors=True)
        elif os.path.exists(path):
            os.remove(path)
        return True

    # -- UI 增强（受权限保护） ---------------------------------------------
    def _m_openFileDialog(self, params):
        from PySide6.QtWidgets import QFileDialog
        parent = self._get_main_window()
        kwargs = {}
        if params.get('filter'):
            kwargs['filter'] = str(params['filter'])
        if params.get('dir'):
            kwargs['dir'] = str(params['dir'])
        path, _ = QFileDialog.getOpenFileName(parent,
                                              str(params.get('title', '选择文件')),
                                              str(params.get('dir', '') or ''),
                                              str(params.get('filter', '')))
        return path or ''

    def _m_saveFileDialog(self, params):
        from PySide6.QtWidgets import QFileDialog
        parent = self._get_main_window()
        path, _ = QFileDialog.getSaveFileName(parent,
                                              str(params.get('title', '保存文件')),
                                              str(params.get('dir', '') or ''),
                                              str(params.get('filter', '')))
        return path or ''

    def _m_inputDialog(self, params):
        from PySide6.QtWidgets import QInputDialog
        parent = self._get_main_window()
        label = str(params.get('label', '输入:'))
        title = str(params.get('title', '输入'))
        default = str(params.get('default', ''))
        value, ok = QInputDialog.getText(parent, title, label, text=default)
        return {'ok': ok, 'text': value}

    def _m_showStatusMessage(self, params):
        fn = getattr(self.controller, 'show_status_message', None)
        if fn is None:
            return False
        fn(str(params.get('text', '')), int(params.get('timeout', 0)))
        return True

    def _m_showAlert(self, params):
        from PySide6.QtWidgets import QMessageBox
        parent = self._get_main_window()
        level = params.get('level', 'info')
        icon = {
            'info': QMessageBox.Icon.Information,
            'warning': QMessageBox.Icon.Warning,
            'critical': QMessageBox.Icon.Critical,
            'question': QMessageBox.Icon.Question,
        }.get(level, QMessageBox.Icon.Information)
        box = QMessageBox(parent)
        box.setIcon(icon)
        box.setWindowTitle(str(params.get('title', 'Yunmo Note')))
        box.setText(str(params.get('text', '')))
        return box.exec()

    # -- Python 库桥 -------------------------------------------------------
    @staticmethod
    def _py_handle_result(handle, name=None):
        """包装一个 Python 对象句柄的返回结果，让 Node 侧识别为“对象”并生成代理。
        使用独立标记键 __py_obj__ 以避免与普通 dict 结果混淆。"""
        return {'__py_obj__': True, '__py_handle__': handle, '__py_name__': name}

    def _m_pyImport(self, params):
        import importlib
        module_name = params.get('module')
        try:
            mod = importlib.import_module(module_name)
        except Exception as e:
            raise RuntimeError('无法导入 Python 库 %s: %s' % (module_name, e))
        return self._py_handle_result(self._py.store(mod), module_name)

    def _m_pyGetAttr(self, params):
        obj = self._py.get(params.get('handle'))
        if obj is None:
            raise ValueError('无效 Python 句柄')
        name = params.get('name')
        # 拒绝下划线开头（含 dunder/私有）的属性，防止经 __class__/__subclasses__/__globals__ 逃逸
        if not isinstance(name, str) or not name or name.startswith('_'):
            raise AttributeError('禁止访问受限属性 %s' % name)
        try:
            attr = getattr(obj, name)
        except AttributeError:
            raise AttributeError('Python 对象无属性 %s' % name)
        return self._py_handle_result(self._py.store(attr), name)

    _PY_CALL_TIMEOUT = 5  # 秒

    def _call_with_timeout(self, func):
        """在工作线程执行 func 并限时等待，避免插件代码阻塞/死循环冻结 GUI。"""
        box = {}

        def _run():
            try:
                box['value'] = func()
            except BaseException as e:
                box['error'] = e

        t = threading.Thread(target=_run, daemon=True)
        t.start()
        t.join(self._PY_CALL_TIMEOUT)
        if t.is_alive():
            raise TimeoutError('Python 调用超时（>%ss），已放弃等待' % self._PY_CALL_TIMEOUT)
        if 'error' in box:
            raise box['error']
        return box.get('value')

    def _resolve_py_args(self, args):
        """把 {__py_handle__:n} 参数解析为已注册对象；无效句柄抛错而非静默传 None。"""
        resolved = []
        for a in args:
            if isinstance(a, dict) and a.get('__py_handle__') is not None:
                obj = self._py.get(a['__py_handle__'])
                if obj is None:
                    raise ValueError('无效 Python 句柄: %r' % a['__py_handle__'])
                resolved.append(obj)
            else:
                resolved.append(a)
        return resolved

    def _m_pyCall(self, params):
        obj = self._py.get(params.get('handle'))
        if obj is None:
            raise ValueError('无效 Python 句柄')
        resolved = self._resolve_py_args(params.get('args') or [])
        # 后台限时执行，避免在 Qt 主线程同步运行插件代码导致界面冻结
        result = self._call_with_timeout(lambda: obj(*resolved))
        if callable(result):
            # 可调用对象：返回句柄，Node 侧生成代理以便继续取属性 / 调用
            return self._py_handle_result(self._py.store(result))
        return result

    def _m_pyRelease(self, params):
        handle = params.get('handle')
        if handle is None:
            raise ValueError('缺少句柄')
        return self._py.release(handle)

    def _resolve_py_path(self, handle, path):
        """沿 path（属性名列表）从 handle 对象逐级取属性，返回末级对象。"""
        obj = self._py.get(handle)
        if obj is None:
            raise ValueError('无效 Python 句柄')
        for name in (path or []):
            if not name:
                continue
            if str(name).startswith('_'):
                raise AttributeError('禁止访问受限属性 %s' % name)
            try:
                obj = getattr(obj, name)
            except AttributeError:
                raise AttributeError('Python 对象无属性 %s' % name)
        return obj

    def _m_pyGetAttrPath(self, params):
        """从句柄沿 path 逐级取属性，保留末级为对象的句柄。供 JS 端惰性链使用。"""
        obj = self._resolve_py_path(params.get('handle'), params.get('path') or [])
        return self._py_handle_result(self._py.store(obj))

    def _m_pyResolvePath(self, params):
        """从句柄沿 path 解析属性（不调用），返回值或对象句柄。
        供 `await math.pi` 这类属性取值。"""
        obj = self._resolve_py_path(params.get('handle'), params.get('path') or [])
        if callable(obj):
            return self._py_handle_result(self._py.store(obj))
        return obj

    def _m_pyResolvePathCall(self, params):
        """从句柄沿 path 解析属性后调用（适用于 `math.sqrt(16)` 的方法调用）。"""
        obj = self._resolve_py_path(params.get('handle'), params.get('path') or [])
        if not callable(obj):
            raise TypeError('Python 对象不可调用')
        resolved = self._resolve_py_args(params.get('args') or [])
        result = self._call_with_timeout(lambda: obj(*resolved))
        if callable(result):
            return self._py_handle_result(self._py.store(result))
        return result


    @staticmethod
    def _restricted_builtins():
        """供 pyExecute 使用的受限内置：屏蔽直接导入/打开/执行原语。"""
        import builtins
        forbidden = {'__import__', 'open', 'eval', 'exec', 'compile', 'input',
                     'breakpoint'}
        return {k: v for k, v in builtins.__dict__.items() if k not in forbidden}

    def _m_pyExecute(self, params):
        code = params.get('code', '')
        # 受限执行环境：屏蔽 __import__/open/eval/exec 等，作为权限 gate 之外的纵深防御
        g = {'__builtins__': self._restricted_builtins()}
        try:
            exec(code, g)
            if '_result' in g:
                return repr(g['_result'])
            return 'ok'
        except Exception as e:
            raise RuntimeError('%s: %s' % (type(e).__name__, e))

    def _get_main_window(self):
        fn = getattr(self.controller, 'get_parent_widget', None)
        return fn() if fn else None

    def _m_getWindowTitle(self, params):
        w = self._get_main_window()
        from PySide6.QtWidgets import QWidget
        return w.windowTitle() if isinstance(w, QWidget) else ''

    def _m_setWindowTitle(self, params):
        w = self._get_main_window()
        from PySide6.QtWidgets import QWidget
        if isinstance(w, QWidget):
            w.setWindowTitle(str(params.get('title', '')))
            return True
        return False

    def _m_readFile(self, params):
        path = params.get('path', '')
        if not path:
            raise ValueError('缺少文件路径')
        with open(path, 'r', encoding='utf-8') as f:
            return f.read()

    def _m_writeFile(self, params):
        path = params.get('path', '')
        if not path:
            raise ValueError('缺少文件路径')
        with open(path, 'w', encoding='utf-8') as f:
            f.write(params.get('content', ''))
        return True

    # -- 结束 --------------------------------------------------------------
    def _report_finish(self, success, text):
        """统一调用结束回调，兼容 2 参与 3 参（带 started 标志）两种签名。"""
        cb = self._on_finish_cb
        if not cb or self._finish_reported:
            return
        self._finish_reported = True
        started = getattr(self, '_started', False)
        try:
            cb(success, text, started)
        except TypeError:
            cb(success, text)

    def _on_finished(self, exit_code, exit_status):
        # 主动关闭（stop/close）引起的结束不当作插件结果上报，避免在关闭
        # 流程中弹出“插件执行成功/失败”的回调或消息框。
        if self._stopping:
            return
        self._report_finish(True, '插件进程退出，code=%s' % exit_code)

    def _on_error(self, error):
        # 主动关闭导致的 Crashed / Killed / CantLaunch 等是预期的，作为信息记录，
        # 避免在正常退出时刷出误导性的 ERROR。
        if self._stopping and error in (
            QProcess.ProcessError.Crashed,
            QProcess.ProcessError.FailedToStart,
        ):
            logger.info("Node 进程在关闭期间按预期结束: %s", error)
            return
        logger.error("Node 进程错误: %s", error)
        self._report_finish(False, 'Node 进程错误: %s' % error)



#明明都尽量拆开了这个文件还是好长
