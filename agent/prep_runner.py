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

"""「讀取備戰」：只讀取並存在本機，由「上傳讀取結果」任務上傳。

不 import AgentServer（理由同 members_runner.py）。
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from maa.context import Context
from maa.custom_action import CustomAction

import local_results as store
from kumi_reader import log
from kumi_reader.device import Device, MaaDevice
from kumi_reader.session import project_root
from prep_flow import TABS, PrepReader, PrepResult, build_upload, known_from, saved_index, to_saved


def read_prep(device: Device, data_dir: Path, now: datetime | None = None) -> bool:
    now = now or datetime.now(timezone.utc)
    period = store.prep_period_start(now)
    previous = store.load_prep(data_dir)
    if previous is not None and previous["periodStart"] != period:
        log.warn(f"本機有一份 {previous['periodStart']} 那場深淵的備戰還沒上傳，已換週，捨棄那份結果。")
        previous = None
    elif previous is not None:
        log.info("本機有同一週還沒上傳的備戰，這次重新讀取；先前讀過 UID 的人不再點開。")
    log.info(f"開始讀取備戰（算 {period} 那場深淵）…")

    def save(result: PrepResult) -> None:
        store.save_prep(data_dir, merge(to_saved(result), previous), now)

    result = PrepReader(device, known=known_from(previous), on_progress=save).run()
    if not result.tabs or not any(t.entries for t in result.tabs):
        log.warn(result.stop_reason or "三個分頁都沒有讀到任何人。")
        if previous is None:
            store.clear_prep(data_dir)
        return False
    save(result)
    if result.stop_reason and not result.stopped:
        log.warn(result.stop_reason)
    counts = "、".join(f"{t.label} {len(t.entries)} 人" for t in result.tabs)
    saved = store.load_prep(data_dir)
    prepared = build_upload(saved["tabs"], period)["uids"] if saved else []
    summary = f"讀到 {counts}；三個分頁都有成績的 {len(prepared)} 人"
    if result.failed:
        summary += f"，{result.failed} 人的 UID 讀不出來"
    if result.complete:
        log.success(f"{summary}。請執行「上傳讀取結果」。")
    elif result.stopped:
        log.warn(f"已依要求停止。{summary}，已存在本機；可以再讀一次，或直接「上傳讀取結果」。")
    else:
        missing = len(TABS) - len(result.tabs)
        log.warn(
            f"{summary}" + (f"，還有 {missing} 個分頁沒讀" if missing > 0 else "")
            + "。可以再讀一次（讀過的人不再點開），或直接「上傳讀取結果」（只記下已確定三個分頁都有成績的人）。"
        )
    return not result.stopped


def merge(tabs: list[dict], previous: dict | None) -> list[dict]:
    """同一週再讀一次時，保留先前讀到、這次還沒讀到的人（備戰榜在一週內只會增加人），
    中途停止也不會少掉先前的結果。"""
    if previous is None:
        return tabs
    merged = []
    # 以分頁順序對應（分頁名稱每週不同，同一週兩次讀到的名稱也可能差一個字）
    old_tabs = {saved_index(t): {**t, "index": saved_index(t)} for t in previous["tabs"]}
    for tab in tabs:
        old = old_tabs.pop(tab["index"], None)
        entries = list(tab["entries"])
        if old is not None:
            seen = {e["uid"] for e in entries if e.get("uid")}
            entries += [e for e in old["entries"] if e.get("uid") and e["uid"] not in seen]
        merged.append({**tab, "entries": entries, "complete": tab["complete"] or bool(old and old["complete"])})
    merged += old_tabs.values()  # 這次還沒讀到的分頁
    return sorted(merged, key=lambda t: t["index"])


class ReadPrepAction(CustomAction):
    """讀取備戰並存在本機。"""

    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        return read_prep(MaaDevice(context), project_root() / "data")
