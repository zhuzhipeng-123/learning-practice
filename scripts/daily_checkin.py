"""Project-owned native evening check-in; independent of the HTTP service."""
import argparse
import json
import os
import sqlite3
import sys
import uuid
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv

from app.config import learning_data_directory, local_timezone
from app.core.idempotency import IdempotencyConflictError
from app.learning.checkin import (
    FIELDS,
    LABELS,
    read_checkin,
    read_reminder,
    reminder_day,
    save_checkin,
)
from app.storage.database import connect_database


def show_window(connection, day, draft_path):
    import tkinter as tk
    from tkinter import messagebox, ttk

    saved = read_checkin(connection, day)
    draft = None
    if draft_path.exists():
        try:
            draft = json.loads(draft_path.read_text(encoding='utf-8'))
        except (ValueError, OSError):
            pass
    root = tk.Tk()
    root.title('今天的自己 · 学习练习')
    root.geometry('440x550')
    root.minsize(400, 520)
    root.configure(background='#f5f7f3')
    frame = ttk.Frame(root, padding=24)
    frame.pack(fill='both', expand=True)
    ttk.Label(frame, text='给今天的自己打个分', font=('Microsoft YaHei UI', 18, 'bold')).pack(anchor='w')
    ttk.Label(frame, text=f'{day}  ·  运动、学习和生活分别记录 0–10 分').pack(anchor='w', pady=(6, 20))
    values = {}
    for field, label in zip(FIELDS, LABELS, strict=True):
        row = ttk.Frame(frame)
        row.pack(fill='x', pady=7)
        ttk.Label(row, text=label, width=10, font=('Microsoft YaHei UI', 12)).pack(side='left')
        values[field] = tk.StringVar(value=str((draft or saved or {}).get(field, '')))
        ttk.Spinbox(row, from_=0, to=10, textvariable=values[field], width=8, font=('Segoe UI', 14)).pack(side='right')
    ttk.Label(frame, text='留句话给今天的自己（最多4000字）').pack(anchor='w', pady=(16, 6))
    note = tk.Text(frame, height=5, wrap='word', font=('Microsoft YaHei UI', 11), undo=True)
    note.pack(fill='both', expand=True)
    note.insert('1.0', (draft or saved or {}).get('note', ''))
    saved_revision = saved['revision'] if saved else 0
    revision = draft.get('expected_revision', saved_revision) if draft else saved_revision
    status = tk.StringVar(value='已恢复未保存的草稿' if draft else '已保存，可修改' if saved else '尚未记录')
    ttk.Label(frame, textvariable=status, wraplength=400).pack(anchor='w', pady=10)
    pending = tuple(draft['pending']) if draft and draft.get('pending') else None
    done = False

    def snapshot():
        return {**{k: values[k].get() for k in FIELDS}, 'note': note.get('1.0', 'end-1c'), 'expected_revision': revision, 'pending': pending}

    def keep_draft():
        draft_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = draft_path.with_suffix('.tmp')
        temporary.write_text(json.dumps(snapshot(), ensure_ascii=False), encoding='utf-8')
        temporary.replace(draft_path)

    def close():
        if not done:
            try:
                keep_draft()
            except OSError as error:
                messagebox.showerror('草稿未保存', str(error), parent=root)
                return
        root.destroy()

    def save():
        nonlocal pending, revision, done
        try:
            raw = snapshot()
            scores = {k: int(raw[k]) for k in FIELDS}
            payload = (scores, raw['note'], revision)
            if pending is None:
                pending = (uuid.uuid4().hex, payload)
            keep_draft()
            result = save_checkin(connection, day, *pending[1], pending[0])
            revision = result['revision']
            original_scores, original_note, original_revision = pending[1]
            original = ({field: original_scores[field] for field in FIELDS}, original_note, original_revision)
            pending = None
            if payload != original:
                status.set('原记录已保存；较新输入仍在，请再次保存。')
                keep_draft()
                return
            done = True
            try:
                draft_path.unlink(missing_ok=True)
            except OSError:
                messagebox.showwarning('已保存', '记录已经保存，但旧草稿文件未能清理。', parent=root)
            root.destroy()
        except (ValueError, OSError, sqlite3.Error, IdempotencyConflictError) as error:
            if isinstance(error, (ValueError, IdempotencyConflictError)):
                pending = None
            # A failed receipt is retried with its original key, never silently overwritten.
            try:
                keep_draft()
            except OSError:
                pass
            if isinstance(error, IdempotencyConflictError):
                reload_button.pack(fill='x', pady=(0, 6))
            messagebox.showerror('尚未保存', str(error), parent=root)

    def refresh_revision():
        nonlocal revision
        previous_revision = revision
        try:
            latest = read_checkin(connection, day)
            if latest:
                summary = ' / '.join(f'{label} {latest[field]}' for field, label in zip(FIELDS, LABELS, strict=True))
                saved_note = latest['note']
                if len(saved_note) > 450:
                    saved_note = saved_note[:450] + '…（可在网页评分记录查看完整备注）'
                latest_text = summary + ('\n\n' + saved_note if saved_note else '')
            else:
                latest_text = '当天尚未保存评分。'
            if not messagebox.askokcancel('核对最新记录',
                    latest_text + '\n\n确定后保留当前输入。再次点保存才会提交修改。', parent=root):
                return
            revision = latest['revision'] if latest else 0
            keep_draft()
        except (OSError, sqlite3.Error) as error:
            revision = previous_revision
            messagebox.showerror('未能保留核对结果', str(error), parent=root)
            return
        reload_button.pack_forget()
        status.set('已核对最新记录，当前输入保留，可再次保存。')

    ttk.Button(frame, text='保存', command=save).pack(fill='x', pady=(4, 6))
    reload_button = ttk.Button(frame, text='读取最新记录并核对', command=refresh_revision)
    root.protocol('WM_DELETE_WINDOW', close)
    root.attributes('-topmost', True)
    root.after(2000, lambda: root.attributes('-topmost', False))
    root.mainloop()


def main():
    import msvcrt
    import tkinter.messagebox as messages
    from datetime import datetime

    parser = argparse.ArgumentParser()
    parser.add_argument('--remind', action='store_true')
    parser.add_argument('--reminder-time', action='store_true')
    args = parser.parse_args()
    load_dotenv(ROOT / '.env', override=False)
    data = learning_data_directory()
    now = datetime.now(local_timezone())
    reminder_time = '23:00'
    settings_db = data / 'learning.db'
    if settings_db.exists():
        with closing(sqlite3.connect(settings_db.resolve().as_uri() + '?mode=ro', uri=True)) as settings:
            settings.row_factory = sqlite3.Row
            if settings.execute("SELECT 1 FROM sqlite_master WHERE name='checkin_reminder'").fetchone():
                reminder_time = read_reminder(settings)['time']
    if args.reminder_time:
        print(reminder_time)
        return
    day = reminder_day(now, reminder_time) if args.remind else now.date()
    lock_dir = data / 'checkin-drafts'
    lock_dir.mkdir(parents=True, exist_ok=True)
    with (lock_dir / f'{day}.lock').open('a+b') as lock:
        lock.seek(0, os.SEEK_END)
        if not lock.tell():
            lock.write(b'0')
            lock.flush()
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            return
        path = data / 'learning.db'
        if not path.exists():
            messages.showerror('请先启动学习练习', '请双击“打开学习练习”，初始化项目后再记录。')
            return
        connection = connect_database(path)
        try:
            if not connection.execute("SELECT 1 FROM sqlite_master WHERE name='daily_checkin'").fetchone():
                messages.showerror('需要更新学习练习', '每日评分尚未加载，请先完成应用更新。没有改动原数据。')
                return
            if args.remind and read_checkin(connection, day):
                return
            show_window(connection, day, lock_dir / f'{day}.json')
        finally:
            connection.close()


if __name__ == '__main__':
    try:
        main()
    except (OSError, sqlite3.Error, ValueError) as error:
        import tkinter.messagebox as messages
        from datetime import UTC, datetime
        log = ROOT / '.runtime' / 'checkin-error.log'
        log.parent.mkdir(exist_ok=True)
        with log.open('a', encoding='utf-8') as output:
            output.write(f'{datetime.now(UTC).isoformat()} {type(error).__name__}: {error}\n')
        messages.showerror('评分窗口未能打开', '已有记录保留，请查看 .runtime/checkin-error.log。')
