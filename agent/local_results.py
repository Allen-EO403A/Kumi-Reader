# Kumi Reader - 讀取「忍者必須死」家族成員與深淵排行並上傳到 Kumi
# Copyright (C) 2026 Allen <allen@umail.tw>
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.

"""讀取結果的本機存檔：讀取任務只存檔，「上傳讀取結果」任務再上傳（decisions.md 第 19 節）。

不 import MaaFramework，方便單元測試。
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

# 家族成員：批次 ID（上傳過未讀完時）、已讀成員、已處理的列、應讀人數、是否讀完、是否還沒上傳
MEMBERS_FILE = "members-progress.json"
# 深淵排行：讀取時間、所屬深淵週期、上傳內容（不含 batchId）
ABYSS_FILE = "abyss-result.json"
# 備戰：讀取時間、所屬深淵週期、三個分頁讀到的名單
PREP_FILE = "prep-result.json"

TAIPEI = timezone(timedelta(hours=8))


def load_members(data_dir: Path) -> dict | None:
    path = data_dir / MEMBERS_FILE
    if not path.exists():
        return None
    progress = json.loads(path.read_text(encoding="utf-8"))
    progress.setdefault("batchId", None)
    progress.setdefault("members", {})
    progress.setdefault("doneKeys", [])
    progress.setdefault("expected", None)
    progress.setdefault("complete", False)
    progress.setdefault("pending", False)  # 0.2 版的進度檔都已上傳過
    return progress


def new_members_progress() -> dict:
    return {"batchId": None, "members": {}, "doneKeys": [], "expected": None, "complete": False, "pending": False}


def save_members(data_dir: Path, progress: dict) -> None:
    _write(data_dir / MEMBERS_FILE, progress)


def clear_members(data_dir: Path) -> None:
    (data_dir / MEMBERS_FILE).unlink(missing_ok=True)


def load_abyss(data_dir: Path) -> dict | None:
    path = data_dir / ABYSS_FILE
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def save_abyss(data_dir: Path, body: dict, read_at: datetime) -> None:
    _write(
        data_dir / ABYSS_FILE,
        {"readAt": read_at.isoformat(), "periodStart": abyss_period_start(read_at), "body": body},
    )


def clear_abyss(data_dir: Path) -> None:
    (data_dir / ABYSS_FILE).unlink(missing_ok=True)


def load_prep(data_dir: Path) -> dict | None:
    path = data_dir / PREP_FILE
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def save_prep(data_dir: Path, tabs: list[dict], read_at: datetime) -> None:
    _write(
        data_dir / PREP_FILE,
        {"readAt": read_at.isoformat(), "periodStart": prep_period_start(read_at), "tabs": tabs},
    )


def clear_prep(data_dir: Path) -> None:
    (data_dir / PREP_FILE).unlink(missing_ok=True)


def prep_period_start(at: datetime) -> str:
    """備戰算哪一場深淵：備戰榜每週日 07:00（台灣時間）更新，那一週算該週週五的深淵週期（與後端相同）。"""
    local = at.astimezone(TAIPEI) - timedelta(hours=7)
    sunday = local.date() - timedelta(days=(local.weekday() + 1) % 7)
    return (sunday + timedelta(days=5)).isoformat()


def abyss_period_start(at: datetime) -> str:
    """深淵週期：週五 20:00（台灣時間）到下一個週五 20:00，以該週五的台灣日期表示（與後端相同）。"""
    local = at.astimezone(TAIPEI) - timedelta(hours=20)
    friday = local.date() - timedelta(days=(local.weekday() - 4) % 7)
    return friday.isoformat()


def _write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
