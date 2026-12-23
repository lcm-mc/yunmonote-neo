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
from typing import List
from .config_manager import config_manager
from .logger import get_logger
from language_manager import get_language_manager

logger = get_logger()

# 插件系统现在只支持 Node.js (.js/.mjs) 与样式包 (.qss)。
# 已取消对批处理 (.bat) 与 VBScript (.vbs) 的支持。
SUPPORTED_PLUGIN_EXTS = ('.js', '.mjs', '.qss')
NODE_PLUGIN_EXTS = ('.js', '.mjs')

def _ui_t(*keys, default=None, **kwargs):
    """便捷获取当前语言的 UI 文案翻译（找不到时回退到 default）"""
    try:
        return get_language_manager().t(*keys, default=default, **kwargs)
    except Exception:
        return default or '.'.join(keys)

PLUGINS_DIR = os.path.join(os.path.dirname(__file__), '..', 'plugins')
if not os.path.exists(PLUGINS_DIR):
    try:
        os.makedirs(PLUGINS_DIR, exist_ok=True)
    except Exception:
        pass


def get_available_plugins() -> List[str]:
    """返回 plugins/ 目录下受支持的插件文件名列表（.js/.mjs/.qss）"""
    try:
        plugins = [
            f for f in os.listdir(PLUGINS_DIR)
            if os.path.isfile(os.path.join(PLUGINS_DIR, f))
            and f.lower().endswith(SUPPORTED_PLUGIN_EXTS)
        ]
        logger.debug('可用插件数量: %d', len(plugins))
        return plugins
    except Exception as e:
        logger.error('读取插件目录失败: %s', e)
        return []


def is_node_plugin(path: str) -> bool:
    """判断是否为 Node.js 插件（.js/.mjs）。"""
    return path.lower().endswith(NODE_PLUGIN_EXTS) if path else False


def is_supported_plugin(path: str) -> bool:
    """判断文件扩展名是否为受支持的插件类型。"""
    return path.lower().endswith(SUPPORTED_PLUGIN_EXTS) if path else False


def plugin_display_name(filename: str) -> str:
    """返回插件的显示名（优先读取文件头部 `@name` 元数据，读不到时回退为去扩展名的文件名）。"""
    name = os.path.basename(str(filename or ''))
    stem = os.path.splitext(name)[0]
    path = os.path.join(PLUGINS_DIR, name)
    try:
        with open(path, 'r', encoding='utf-8', errors='replace') as f:
            head = f.read(4096)
        import re as _re
        m = _re.search(r'(?m)^[ \t]*(?:(?://|#|/\*|\*|<!--)[ \t]*)?@name[ \t]+(.+?)[ \t]*(?:\*/|-->)?[ \t]*$', head)
        if m:
            display = m.group(1).strip()
            if 0 < len(display) <= 80:
                return display
    except Exception:
        pass
    return stem


def plugin_permissions(filename: str) -> List[str]:
    """返回插件在文件头部声明的 @permission 权限列表（.qss 或读取失败时返回空列表）。"""
    name = os.path.basename(str(filename or ''))
    path = os.path.join(PLUGINS_DIR, name)
    if not is_node_plugin(path):
        return []
    try:
        from app.node_plugin_host import parse_permissions
        return sorted(parse_permissions(path))
    except Exception as e:
        logger.warning('读取插件权限失败 %s: %s', name, e)
        return []


def plugin_source(filename: str):
    """读取插件文件内容（读不到时返回 None）。"""
    name = os.path.basename(str(filename or ''))
    path = os.path.join(PLUGINS_DIR, name)
    try:
        with open(path, 'r', encoding='utf-8', errors='replace') as f:
            return f.read()
    except Exception:
        return None


def plugin_required_permissions(filename: str, source: str = None) -> List[str]:
    """根据插件源码实际调用的桥接方法，推导其需要的权限（用于运行前提示）。

    在「文件头部声明的权限」基础上，扫描 `yunmo.<method>(` 调用，再经主进程的
    权限映射表推导；返回值总是包含声明权限（保证只多报不少报）。
    """
    name = os.path.basename(str(filename or ''))
    path = os.path.join(PLUGINS_DIR, name)
    if not is_node_plugin(path):
        return []
    needed = set()
    try:
        from app.node_plugin_host import _METHOD_PERMISSIONS
    except Exception:
        _METHOD_PERMISSIONS = {}
    try:
        if source is None:
            source = plugin_source(name)
        if source:
            import re as _re
            for m in _re.finditer(r'yunmo\.([A-Za-z_]\w*)\s*\(', source):
                perm = _METHOD_PERMISSIONS.get(m.group(1))
                if perm:
                    needed.add(perm)
    except Exception as e:
        logger.warning('推导插件所需权限失败 %s: %s', name, e)
    try:
        needed |= set(plugin_permissions(filename))
    except Exception:
        pass
    return sorted(needed)


def remove_plugin_file(filename: str) -> None:
    """删除插件目录中的指定插件文件，并同步移除已加载记录。"""
    name = os.path.basename(str(filename or ''))
    if not name:
        raise ValueError('无效的插件名')
    path = os.path.join(PLUGINS_DIR, name)
    os.remove(path)
    if is_supported_plugin(name):
        remove_loaded_plugin(name)


def add_loaded_plugin(filename: str) -> None:
    loaded = config_manager.get('loaded_plugins', []) or []
    if filename not in loaded:
        loaded.append(filename)
        config_manager.set('loaded_plugins', loaded)
        logger.info('已将插件添加到已加载列表: %s', filename)       #有人一直叫我妈妈怎么办qaq别搞我才初三


def remove_loaded_plugin(filename: str) -> None:
    loaded = config_manager.get('loaded_plugins', []) or []
    if filename in loaded:
        loaded.remove(filename)
        config_manager.set('loaded_plugins', loaded)
        logger.info('已从已加载列表移除插件: %s', filename)


def load_plugins(app=None) -> List[str]:
    """加载配置中记录的 .qss 插件（由 'loaded_plugins' 指定）。如果提供了 QApplication，则应用样式。
    返回已成功加载的插件文件名列表。
    """
    loaded = config_manager.get('loaded_plugins', []) or []
    applied = []
    combined_qss = ''
    for fname_raw in loaded:
        # 归一化为 basename，防止配置里含 ../ 的条目路径穿越读取任意文件
        fname = os.path.basename(str(fname_raw))
        if not fname:
            continue
        path = os.path.join(PLUGINS_DIR, fname)
        if not os.path.exists(path):
            logger.warning('已配置但找不到插件文件，跳过: %s', path)
            continue
        if not fname.lower().endswith('.qss'):
            logger.warning('插件不是 .qss 文件，跳过: %s', fname)
            continue
        try:
            with open(path, 'r', encoding='utf-8') as f:
                qss = f.read()
            combined_qss += '\n' + qss
            applied.append(fname)
            logger.info('加载样式插件: %s', fname)
        except Exception as e:
            logger.error('读取 qss 插件失败 %s: %s', fname, e)
            continue
    if app and combined_qss:
        try:
            app.setStyleSheet(combined_qss)
            logger.info('已应用 %d 个 qss 插件样式', len(applied))
        except Exception as e:
            logger.error('应用样式失败: %s', e)
    return applied


def execute_plugin(plugin_path: str) -> (bool, str):
    """兼容 UI：执行插件。

    - 对于 .qss 样式插件：加载并记录为已加载。
    - 对于 .js/.mjs Node.js 插件：此函数返回 (None, ...)，由调用方经由
      NodePluginHost（Qt 主线程、QProcess）真正启动。
    - 对于不支持的扩展名（含已取消的 .bat/.vbs）：返回失败提示。

    返回 (success, message)：执行结果和消息。success 为 None 表示需 GUI 宿主处理。
    """
    try:
        if not os.path.exists(plugin_path):
            return False, _ui_t('messages', 'plugin_file_not_exist', default='插件文件不存在')
        name = os.path.basename(plugin_path)
        if not is_supported_plugin(plugin_path):
            ext = os.path.splitext(name)[1]
            logger.warning('不支持的插件类型: %s', ext)
            return False, _ui_t('messages', 'plugin_unsupported_type', ext=ext, default=f'不支持的插件类型：{ext}')
        if is_node_plugin(plugin_path):
            # Node.js 插件：复制到插件目录后标记成功后，由 GUI 宿主启动
            dest = os.path.join(PLUGINS_DIR, name)
            if os.path.abspath(plugin_path) != os.path.abspath(dest):
                try:
                    import shutil
                    shutil.copy2(plugin_path, dest)
                    logger.info('已将插件复制到插件目录: %s', dest)
                except Exception as e:
                    logger.error('复制插件失败: %s', e)
                    return False, _ui_t('messages', 'plugin_copy_failed', error=str(e), default=f'复制插件失败: {e}')
            add_loaded_plugin(name)
            return None, os.path.abspath(dest)
        # .qss 样式插件（原有逻辑）
        if not fname_is_qss(name):
            return False, _ui_t('messages', 'plugin_unsupported_type', ext=os.path.splitext(name)[1], default=f'不支持的插件类型：{os.path.splitext(name)[1]}')
        dest = os.path.join(PLUGINS_DIR, name)
        if os.path.abspath(plugin_path) != os.path.abspath(dest):
            try:
                import shutil
                shutil.copy2(plugin_path, dest)
                logger.info('已将插件复制到插件目录: %s', dest)
            except Exception as e:
                logger.error('复制插件失败: %s', e)
                return False, _ui_t('messages', 'plugin_copy_failed', error=str(e), default=f'复制插件失败: {e}')
        add_loaded_plugin(name)
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance()
        if app:
            load_plugins(app)
        return True, _ui_t('messages', 'plugin_loaded_recorded', default='插件加载并记录成功')
    except Exception as e:
        logger.error('执行插件失败: %s', e)
        return False, str(e)


def fname_is_qss(name: str) -> bool:
    """是否为 .qss 样式文件。"""
    return name.lower().endswith('.qss') if name else False
