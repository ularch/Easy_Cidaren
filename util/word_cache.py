import json
import os
from contextlib import closing
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory

from log.log import Log
from util.storage import data_path

cache_logger = Log('word_cache')


def _cache_path():
    root = Path(__file__).resolve().parents[1]
    target = data_path(root, 'word_cache.sqlite3')
    legacy = root / 'config' / target.name
    if not getattr(sys, 'frozen', False) and not target.exists() and legacy.is_file():
        # 只迁移旧版源码运行生成的数据库，SQLite 备份包含已提交的 WAL 数据。
        target.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=target.parent) as folder:
            candidate = Path(folder) / target.name
            with closing(sqlite3.connect(legacy.as_uri() + '?mode=ro', uri=True)) as src, \
                    closing(sqlite3.connect(candidate)) as dst:
                src.backup(dst)
            try:
                os.link(candidate, target)  # 其他进程已完成迁移时，不覆盖它的新记录。
            except FileExistsError:
                pass
    return target


def lookup(key):
    """读取本地查词结果, 缺失或损坏时返回 None, 交给调用方重新查词。"""
    try:
        path = _cache_path()
        if not path.is_file():
            return None
        with closing(sqlite3.connect(path, timeout=1)) as connection:
            row = connection.execute(
                'SELECT response FROM word_cache WHERE course = ? AND unit = ? AND word = ?',
                tuple(str(part) for part in key),
            ).fetchone()
        if row:
            result = json.loads(row[0])
            return result if isinstance(result, dict) else None
    except (OSError, sqlite3.Error, ValueError, TypeError) as error:
        cache_logger.logger.warning(f'读取本地查词缓存失败: {error}')
    return None


def save(key, result, limit=2000):
    """事务写入查词结果, 超限按 FIFO 淘汰; 更新与命中不改变插入顺序。"""
    if not isinstance(result, dict) or limit <= 0:
        return False
    try:
        payload = json.dumps(result, ensure_ascii=False)
        path = _cache_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        parts = tuple(str(part) for part in key)
        with closing(sqlite3.connect(path, timeout=1)) as connection, connection:
            # 在读取条数前获取写锁, 避免多个进程同时插入导致超过上限。
            connection.execute('BEGIN IMMEDIATE')
            connection.execute(
                'CREATE TABLE IF NOT EXISTS word_cache ('
                'course TEXT NOT NULL, unit TEXT NOT NULL, word TEXT NOT NULL, '
                'response TEXT NOT NULL, PRIMARY KEY (course, unit, word))'
            )
            updated = connection.execute(
                'UPDATE word_cache SET response = ? WHERE course = ? AND unit = ? AND word = ?',
                (payload, *parts),
            )
            if updated.rowcount == 0:
                connection.execute(
                    'INSERT INTO word_cache (course, unit, word, response) VALUES (?, ?, ?, ?)',
                    (*parts, payload),
                )
            # 旧版本的表已自带 rowid, 无需新增字段或重建数据库。
            count = connection.execute('SELECT COUNT(*) FROM word_cache').fetchone()[0]
            if count > limit:
                connection.execute(
                    'DELETE FROM word_cache WHERE rowid IN ('
                    'SELECT rowid FROM word_cache ORDER BY rowid LIMIT ?)',
                    (count - limit,),
                )
        return True
    except (OSError, sqlite3.Error, ValueError, TypeError) as error:
        cache_logger.logger.warning(f'保存本地查词缓存失败: {error}')
        return False
