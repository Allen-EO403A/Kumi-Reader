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

"""讀取備戰副本（decisions.md 第 23 節「備戰讀取」）。

備戰副本右側有三個分頁（每週的玩法不同，例如消滅蝙蝠、收集金幣、切西瓜），每個分頁列出這週有打的族員（名次、暱稱、
職位、本週最好成績），沒打的人不會出現。三個分頁都有成績的人算完成備戰。
名單沒有 UID：點頭像開出與家族成員相同的個人視窗讀 UID（members_flow 共用）。
暱稱＋職位已在前面讀過、而且只對到一個 UID 時直接沿用，不再點開（同一個分頁內不沿用）。
每個分頁先滑到最上面，以名次合併前後頁（與深淵排行相同），滑動後畫面不變代表到底。
座標為 1920×1080 原始解析度，取自 2026-10-31 實機截圖。
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

import numpy as np

from kumi_reader import log
from kumi_reader.device import Device, Roi, StopRequested, region_changed
from kumi_reader.text import parse_int, parse_name, parse_role
from members_flow import PROFILE_CLOSE, MembersReader

# 右側三個分頁：點擊位置、判斷是否選取的像素（選取時為淺色，約 RGB 215,203,227；沒選約 143,113,175）、
# 分頁名稱的區域。每週的玩法（名稱）不同，只照位置讀，名稱只用在執行紀錄。
TABS: tuple[tuple[tuple[int, int], tuple[int, int], Roi], ...] = (
    ((1096, 47), (1000, 47), (960, 15, 270, 70)),
    ((1427, 47), (1300, 47), (1290, 15, 270, 70)),
    ((1757, 47), (1650, 47), (1620, 15, 270, 70)),
)
# v0.5.0 的本機結果以名稱記分頁（當時三個分頁固定是這三個）
LEGACY_TAB_NAMES = ("消滅蝙蝠", "收集金幣", "切西瓜")
HEADER_ROI: Roi = (1620, 100, 240, 52)  # 欄位標題「本週最好成績」

LIST_TOP, LIST_BOTTOM = 150, 1009  # 表頭下緣的深色線～底部「每週日 07:00更新」
# 分隔線是深色（約 RGB 64,45,84），用暱稱與成績之間、面板右緣兩欄判斷（長暱稱到 x≈1420 為止）
SEPARATOR_BANDS = ((1500, 1600), (1860, 1910))
ROW_MIN, ROW_MAX = 105, 132  # 完整露出的一列高度（列距約 122；第 1 名上緣被表頭蓋住約 8 px）


def row_rank_roi(top: int) -> Roi:
    return (945, top + 18, 105, 76)


def row_name_roi(top: int) -> Roi:
    return (1160, top + 12, 420, 56)


def row_role_roi(top: int) -> Roi:
    return (1160, top + 62, 100, 46)


def row_score_roi(top: int) -> Roi:
    return (1640, top + 30, 210, 60)


def row_avatar(top: int) -> tuple[int, int]:
    return (1103, top + 56)


DRAG_X = 1400
DRAG_FROM, DRAG_TO = 900, 500  # 往下捲約 3 列（畫面約 7 列，前後一定有重疊）
DRAG_BACK = 180  # 名次有缺號時往回拖的距離（約 1.5 列）
TOP_FROM, TOP_TO = 260, 950  # 回到最上面
SETTLE_SECONDS = 0.6
LIST_REGION: Roi = (940, 160, 975, 835)


def find_row_tops(image: np.ndarray) -> list[int]:
    """完整露出的列：回傳每列上緣的 y（上一條深色線的下緣）。"""
    dark = np.ones(LIST_BOTTOM - LIST_TOP, dtype=bool)
    for x0, x1 in SEPARATOR_BANDS:
        dark &= image[LIST_TOP:LIST_BOTTOM, x0:x1].astype(float).mean(axis=(1, 2)) < 120
    groups: list[list[int]] = []
    for offset in np.flatnonzero(dark):
        y = LIST_TOP + int(offset)
        if groups and y - groups[-1][1] <= 3:
            groups[-1][1] = y
        else:
            groups.append([y, y])
    return [a[1] + 1 for a, b in zip(groups, groups[1:]) if ROW_MIN <= b[0] - a[1] - 1 <= ROW_MAX]


@dataclass
class PrepEntry:
    rank: int
    name: str | None
    role: str | None
    uid: str | None  # 讀不出 UID 時為 None


@dataclass
class TabResult:
    index: int  # 第幾個分頁（0 起）
    name: str | None = None  # 畫面上讀到的分頁名稱，讀不出來時為 None
    entries: list[PrepEntry] = field(default_factory=list)
    complete: bool = False

    @property
    def label(self) -> str:
        return f"第 {self.index + 1} 個分頁" + (f"「{self.name}」" if self.name else "")

    @property
    def uids(self) -> set[str]:
        return {e.uid for e in self.entries if e.uid}


@dataclass
class PrepResult:
    tabs: list[TabResult] = field(default_factory=list)
    stop_reason: str | None = None
    stopped: bool = False  # 使用者按了停止

    @property
    def failed(self) -> int:
        return sum(1 for t in self.tabs for e in t.entries if e.uid is None)

    @property
    def complete(self) -> bool:
        return len(self.tabs) == len(TABS) and all(t.complete for t in self.tabs) and self.failed == 0

    def prepared_uids(self) -> list[str]:
        """三個分頁都有成績的 UID。分頁沒讀完時只是少記一些人。"""
        if len(self.tabs) < len(TABS):
            return []
        common = set.intersection(*(t.uids for t in self.tabs))
        return sorted(common)


def key_of(name: str | None, role: str | None) -> tuple[str, str] | None:
    return (name, role or "") if name else None


class PrepReader:
    """known：先前讀過的（暱稱, 職位）→ UID（同一週先前的本機結果，用來少點幾次頭像）。"""

    def __init__(
        self,
        device: Device,
        max_pages: int = 60,
        retries: int = 3,
        known: dict[tuple[str, str], set[str]] | None = None,
        on_progress=None,
    ):
        self.d = device
        self.max_pages = max_pages
        self.retries = retries
        self.known: dict[tuple[str, str], set[str]] = {k: set(v) for k, v in (known or {}).items()}
        self.on_progress = on_progress or (lambda result: None)
        self.profile = MembersReader(device, retries=retries)
        self.last_image: np.ndarray | None = None

    # -- 畫面確認 --
    def _on_tab(self, image: np.ndarray, index: int) -> bool:
        x, y = TABS[index][1]
        return float(image[y, x].astype(float).mean()) > 190 and "成績" in self.d.ocr(image, HEADER_ROI)

    def _wait(self, check, seconds: float = 0.6, tries: int | None = None) -> np.ndarray | None:
        for _ in range(tries or self.retries + 2):
            self.d.sleep(seconds)
            image = self.d.screencap()
            self.last_image = image
            if check(image):
                return image
        return None

    def _drag(self, y1: int, y2: int) -> np.ndarray:
        self.d.drag(DRAG_X, y1, y2)
        self.d.sleep(SETTLE_SECONDS)
        return self.d.screencap()

    def _scroll_to_top(self, image: np.ndarray) -> np.ndarray:
        for _ in range(self.max_pages):
            after = self._drag(TOP_FROM, TOP_TO)
            if not region_changed(image, after, LIST_REGION):
                return after
            image = after
        return image

    # -- 主流程 --
    def run(self) -> PrepResult:
        result = PrepResult()
        try:
            return self._run(result)
        except StopRequested:
            result.stopped = True
            result.stop_reason = "已依要求停止。"
            return result

    def _run(self, result: PrepResult) -> PrepResult:
        image = self.d.screencap()
        if "成績" not in self.d.ocr(image, HEADER_ROI):
            result.stop_reason = "目前不在備戰副本的排行畫面。請打開備戰副本（右側有三個分頁）後再執行。"
            return result
        for index, (at, _pixel, label_roi) in enumerate(TABS):
            self.d.click(*at)
            image = self._wait(lambda img, i=index: self._on_tab(img, i))
            if image is None:
                result.stop_reason = f"切不到第 {index + 1} 個分頁，已停止，已讀部分存在本機。"
                return result
            tab = TabResult(index=index, name="".join(self.d.ocr(image, label_roi).split()) or None)
            result.tabs.append(tab)
            log.info(f"讀取{tab.label}…")
            if not self._read_tab(image, index, tab, result):
                return result
            log.info(f"{tab.label}讀到 {len(tab.entries)} 人。")
        return result

    def _page(self, image: np.ndarray) -> list[tuple[int, int | None, str, str]]:
        """畫面上有內容的列：（上緣, 名次或 None, 暱稱原文, 職位原文）。"""
        rows = []
        for top in find_row_tops(image):
            if parse_int(self.d.ocr(image, row_score_roi(top))) is None:
                continue
            rows.append(
                (
                    top,
                    parse_int(self.d.ocr(image, row_rank_roi(top))),
                    self.d.ocr(image, row_name_roi(top)),
                    self.d.ocr(image, row_role_roi(top)),
                )
            )
        return rows

    @staticmethod
    def _base(page: list[tuple[int, int | None, str, str]]) -> int | None:
        """這一頁第一列的名次：名次減去在頁中的位置，取最多列一致的值（前三名是圖示，讀不出來）。"""
        bases = [rank - i for i, (_t, rank, _n, _r) in enumerate(page) if rank is not None and rank >= 1]
        return Counter(bases).most_common(1)[0][0] if bases else None

    def _read_tab(self, image: np.ndarray, index: int, tab: TabResult, result: PrepResult) -> bool:
        """讀完一個分頁回傳 True；中途停下時寫好 stop_reason 回傳 False。"""
        image = self._scroll_to_top(image)
        used_here: set[tuple[str, str]] = set()  # 同一分頁內同名的人不沿用 UID
        at_top = True
        for _ in range(self.max_pages):
            page = self._page(image)
            base = self._base(page) if page else len(tab.entries) + 1
            if at_top and base is None:
                base = 1
            for _retry in range(self.retries):
                if base is not None and (base == 1 if at_top else base <= len(tab.entries) + 1):
                    break
                if at_top:
                    break
                image = self._drag(DRAG_TO, DRAG_TO + DRAG_BACK)  # 可能滑過頭：往回拖再讀
                page = self._page(image)
                base = self._base(page) if page else len(tab.entries) + 1
            if base is None or (base != 1 if at_top else base > len(tab.entries) + 1):
                result.stop_reason = (
                    f"{tab.label}最上面不是第 1 名，已停止。"
                    if at_top
                    else f"{tab.label}讀到第 {len(tab.entries)} 名後找不到接續的名次，為避免漏讀已停止，已讀部分存在本機。"
                )
                return False
            for i, (top, _rank, name_text, role_text) in enumerate(page):
                rank = base + i
                if rank <= len(tab.entries):
                    continue  # 滑動後重複出現的列
                if not self._read_row(top, rank, name_text, role_text, tab, used_here, index):
                    result.stop_reason = f"{tab.label}關閉個人視窗後沒有回到排行畫面，已停止，已讀部分存在本機。"
                    return False
                self.on_progress(result)
            at_top = False
            before = image
            image = self._drag(DRAG_FROM, DRAG_TO)
            if not region_changed(before, image, LIST_REGION):
                tab.complete = True  # 滑動後畫面不變：已到底
                return True
        result.stop_reason = f"{tab.label}讀取頁數超過上限，已停止，已讀部分存在本機。"
        return False

    def _read_row(
        self,
        top: int,
        rank: int,
        name_text: str,
        role_text: str,
        tab: TabResult,
        used_here: set[tuple[str, str]],
        index: int,
    ) -> bool:
        name, role = parse_name(name_text), parse_role(role_text)
        key = key_of(name, role)
        known = self.known.get(key) if key else None
        if key and key not in used_here and known and len(known) == 1:
            tab.entries.append(PrepEntry(rank, name, role, next(iter(known))))
            used_here.add(key)
            return True
        member = self.profile.read_profile_at(*row_avatar(top))
        uid = member["uid"] if member else None
        if uid is None:
            log.warn(f"{tab.label}第 {rank} 名（{name or '讀不出暱稱'}）的 UID 讀不出來，先略過。")
        tab.entries.append(PrepEntry(rank, name, role, uid))
        if key and uid:
            self.known.setdefault(key, set()).add(uid)
            used_here.add(key)
        return self._back_to_tab(index)

    def _back_to_tab(self, index: int) -> bool:
        """關閉個人視窗後回到排行畫面；視窗還開著（關閉沒點到）時再點一次 X。"""
        for _ in range(self.retries):
            if self._wait(lambda img: self._on_tab(img, index), seconds=0.9, tries=5) is not None:
                return True
            if self.last_image is not None and self.profile._profile_open(self.last_image):
                self.d.click(*PROFILE_CLOSE)  # 視窗還開著時，這個位置是視窗的 X，點了是安全的
        return False


def known_from(saved: dict | None) -> dict[tuple[str, str], set[str]]:
    """本機先前的結果：（暱稱, 職位）→ UID。"""
    known: dict[tuple[str, str], set[str]] = {}
    for tab in (saved or {}).get("tabs", []):
        for e in tab["entries"]:
            key = key_of(e.get("name"), e.get("role"))
            if key and e.get("uid"):
                known.setdefault(key, set()).add(e["uid"])
    return known


def saved_index(tab: dict) -> int:
    """本機結果中的分頁是第幾個；v0.5.0 的結果沒有 index，以當時固定的名稱換算。"""
    if "index" in tab:
        return tab["index"]
    return LEGACY_TAB_NAMES.index(tab["name"])


def to_saved(result: PrepResult) -> list[dict]:
    return [
        {
            "index": t.index,
            "name": t.name,
            "complete": t.complete,
            "entries": [
                {"rank": e.rank, "name": e.name, "role": e.role, "uid": e.uid} for e in t.entries
            ],
        }
        for t in result.tabs
    ]


def build_upload(tabs: list[dict], period_start: str) -> dict:
    uid_sets = [{e["uid"] for e in t["entries"] if e.get("uid")} for t in tabs]
    uids = sorted(set.intersection(*uid_sets)) if len(uid_sets) == len(TABS) else []
    failed = sum(1 for t in tabs for e in t["entries"] if not e.get("uid"))
    return {
        "periodStart": period_start,
        "uids": uids,
        "complete": len(tabs) == len(TABS) and all(t["complete"] for t in tabs) and failed == 0,
        "tabCounts": [len(t["entries"]) for t in tabs],
    }
