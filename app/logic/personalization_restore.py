"""Selective restore, including installations predating persistent originals."""
import filecmp
import hashlib
from html import unescape
import os
from pathlib import Path
import re
import uuid

from .font_config import FontConfigManager
from .font_replacer import FontReplacer
from .resource_originals import ResourceOriginals

LABELS = {'video': '开屏动画', 'start_button': '开始按钮背景', 'sound': '启动音效', 'font': '全局字体'}

# Exact templates before 03113c3, after replacing only the inserted values.
_OLD_LOCAL = '1bbfae02cd51110d6df9235a46b1b2fd8e7613e2d8c8d15c499b20cfc22223c4'
_OLD_GLOBAL = '415e54543404b419fcabad0f608a8c6a466132809f9ff36f289012a9e265a361'


def _read_conf(path):
    if not path.is_file() or path.stat().st_size > 256 * 1024:
        return ''
    try:
        return path.read_text(encoding='utf-8-sig')
    except UnicodeError:
        return ''


def _old_template(text, family, digest):
    edits = re.compile(r'(<edit name="family"[^>]*>\s*<string>)' + re.escape(family) + r'</string>')
    template = edits.sub(r'\g<1>FONTNAME</string>', text)
    return hashlib.sha256(template.encode()).hexdigest() == digest


def _installed_filename(text):
    patterns = re.findall(r'<fontpattern>([^<]+)</fontpattern>', text)
    if len(patterns) != 8:
        return None
    family, _, filename = patterns[-3:]
    if text == FontConfigManager.generate_fonts_conf(unescape(family), unescape(filename)):
        filename = unescape(filename)
    else:
        block = f'<fontpattern>{family}</fontpattern>\n\t<fontpattern>.ttf</fontpattern>\n\t<fontpattern>{filename}</fontpattern>'
        template = text.replace(block, '<fontpattern>FONTNAME</fontpattern>\n\t<fontpattern>.ttf</fontpattern>\n\t<fontpattern>FONTFILENAME</fontpattern>')
        if not _old_template(template, family, _OLD_LOCAL):
            return None
    if (re.search(r'[<>:"/\\|?*\x00-\x1f]', filename) or Path(filename).is_reserved()
            or Path(filename).suffix.lower() not in ('.ttf', '.otf', '.ttc')):
        return None
    return filename


def _tool_global(text):
    match = re.search(r'<edit name="family" mode="assign">\s*<string>([^<]+)</string>', text)
    if not match:
        return False
    family = match.group(1)
    scale = re.search(r'<double>([0-9.]+)</double>', text)
    if scale and text == FontConfigManager.generate_global_conf(unescape(family), scale.group(1)):
        return True
    return _old_template(text, family, _OLD_GLOBAL)


def _quarantine_fonts(originals, source, missing_backup):
    fonts = originals.game/'game/csgo/panorama/fonts'
    local = originals._target(fonts/'fonts.conf')
    shared = originals._target(originals.game/'game/core/panorama/fonts/conf.d/42-repl-global.conf')
    filename = _installed_filename(_read_conf(local))
    paths = []
    if filename:
        paths.append(local)
        installed = originals._target(fonts/filename)
        if installed.is_file() and (not source or Path(source) != installed):
            paths.append(installed)
    elif missing_backup and source:
        # Steam can restore the .conf files while leaving a loose font behind.
        # Match the external source byte for byte, never by basename alone.
        src = Path(source)
        if (src.is_absolute() and not src.drive.startswith('\\\\')
                and src.suffix.lower() in ('.ttf', '.otf', '.ttc')
                and ':' not in src.name and src.is_file() and not src.resolve().is_relative_to(fonts)):
            for name in {src.name, FontReplacer.installed_font_filename(src)}:
                copy = originals._target(fonts/name)
                if copy.is_file() and not copy.samefile(src) and filecmp.cmp(copy, src, shallow=False):
                    paths.append(copy)
    if _tool_global(_read_conf(shared)):
        paths.append(shared)
    if not paths:
        return False
    # Preserve the exact files, also when the first backup already held an old override.
    dest = originals._check_path(originals.root/('legacy-' + uuid.uuid4().hex))
    dest.mkdir(parents=True)
    with originals._rollback(paths):
        for path in paths:
            path.rename(dest/path.name)
    return True


def _clear_game_cache(game):
    """Only invalidate Fontconfig entries for this installation, never Windows font caches."""
    temp = Path(os.environ.get('TEMP') or Path.home())/'fontconfig'
    roots = [(game/'game'/part/'panorama/fonts').as_posix().lower().encode() for part in ('csgo', 'core')]
    for directory in (temp, temp/'cache', Path.home()/'.fontconfig'):
        if not directory.is_dir() or directory.resolve() != directory.absolute():
            continue
        for path in directory.glob('*.cache-*'):
            if not re.fullmatch(r'[a-fA-F0-9]{32}-(?:le|be)(?:32|64)\.cache-\d+', path.name):
                continue
            if path.is_symlink() or not path.is_file():
                continue
            with path.open('rb') as stream:
                fields = stream.read(4096).lower().replace(b'\\', b'/').split(b'\0')
            if any(root in fields for root in roots):
                path.unlink()


def _restore_one(game, config, kind):
    originals = ResourceOriginals(game, kind)
    key = 'current_' + kind
    source = config.get(key + '_path')
    result = originals.restore()
    if not result['success'] and not result.get('missing_backup'):
        return 'failed', result['error']
    if not result['success'] and kind != 'font':
        if not source and not config.get(key):
            return 'unchanged', '无替换记录或备份，保留现有文件'
        return 'verify', '缺少原文件备份，保留现有文件'

    # Remove the repair binding first so startup cannot put the custom font back.
    changes = {key + '_path': '', key: ''}
    if kind == 'font':
        changes['font_ui_scale'] = 1.0
    for field, value in changes.items():
        if isinstance(config, dict):
            config[field] = value
        else:
            config.set(field, value)
    status, detail = 'restored', '已还原替换前的备份'
    if kind == 'font':
        if _quarantine_fonts(originals, source, result.get('missing_backup')):
            status, detail = 'verify', '已解除绑定，旧版残留已移到备份目录'
        elif not result['success']:
            status, detail = 'verify', '已解除绑定，无原始备份，保留未识别文件'
        try:
            _clear_game_cache(originals.game)
        except OSError:
            detail += '（字体缓存未完全清理）'
    return status, detail


def restore_personalization(game_root, config, kinds):
    selected = tuple(dict.fromkeys(kinds))
    if not all(kind in LABELS for kind in selected):
        raise ValueError('未知个性化项目')
    results = {}
    for kind in selected:
        try:
            if not game_root or not (Path(game_root)/'game/csgo').is_dir():
                raise ValueError('请先设置正确的 CS2 目录')
            results[kind] = _restore_one(game_root, config, kind)
        except Exception as error:
            results[kind] = 'failed', str(error)
    return results
