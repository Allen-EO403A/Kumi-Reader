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

"""離線測試用的假備戰副本：三個分頁的排行、個人視窗與滑動，實作 Device 介面。"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

import members_flow as M
import prep_flow as P
from fake_game import draw_uid

ROW_BG = (215, 191, 203)  # BGR，列背景約 RGB(203,191,215)
DARK = (84, 45, 64)  # BGR，分隔線與表頭約 RGB(64,45,84)
TAB_ON, TAB_OFF = (227, 203, 215), (175, 113, 143)
TOPS = [159, 281, 403, 525, 647, 769]  # 每頁 6 列（實機約 7 列）


@dataclass
class Player:
    uid: str
    name: str
    role: str = "豪傑"
    readable: bool = True  # 個人視窗的 UID 讀得出來


@dataclass
class FakePrep:
    tabs: list[list[Player]]  # 每個分頁依名次排列的玩家
    on_page: bool = True
    tab: int = 1  # 打開時停在第 2 個分頁
    labels: tuple[str, ...] = ("消滅蝙蝠", "收集金幣", "切西瓜")  # 分頁名稱（每週不同）
    offset: int = 0  # 目前畫面第一列是第幾位（0 起）
    mode: str = "list"  # list / dress / info
    current: Player | None = None
    avatar_clicks: int = 0
    snapshots: dict[int, tuple] = field(default_factory=dict)

    def _page_players(self) -> list[Player]:
        return self.tabs[self.tab][self.offset : self.offset + len(TOPS)]

    def screencap(self) -> np.ndarray:
        image = np.zeros((1080, 1920, 3), dtype=np.uint8)
        image[:, :] = ROW_BG
        if self.on_page:
            image[150:159, 936:] = DARK
            image[1000:1010, 936:] = DARK
            for top in TOPS[1:] + [TOPS[-1] + 122]:
                image[top - 3 : top, 936:] = DARK
            # 每一頁的內容不同（判斷滑動後畫面是否改變），避開找分隔線的空白欄
            image[160:995, 1200:1450] = (40 + self.tab * 50 + self.offset * 37) % 256
            for i, (_at, (x, y), _label) in enumerate(P.TABS):
                on = i == self.tab and self.mode == "list"
                image[y - 5 : y + 5, x - 5 : x + 5] = TAB_ON if on else TAB_OFF
        if self.mode == "info" and self.current and self.current.readable:
            draw_uid(image, self.current.uid)
        self.snapshots[id(image)] = (self.mode, self.tab, self.offset, self.current)
        return image

    def ocr(self, image: np.ndarray, roi) -> str:
        mode, tab, offset, current = self.snapshots[id(image)]
        roi = tuple(roi)
        if not self.on_page:
            return ""
        if mode == "list":
            if roi == P.HEADER_ROI:
                return "本週最好成績"
            for (_at, _px, label_roi), label in zip(P.TABS, self.labels):
                if roi == label_roi:
                    return label
            players = self.tabs[tab][offset : offset + len(TOPS)]
            for i, (top, player) in enumerate(zip(TOPS, players)):
                rank = offset + i + 1
                if roi == P.row_rank_roi(top):
                    return "" if rank <= 3 else str(rank)  # 前三名是金銀銅圖示
                if roi == P.row_name_roi(top):
                    return player.name
                if roi == P.row_role_roi(top):
                    return player.role
                if roi == P.row_score_roi(top):
                    return str(500 - rank)
            return ""
        if roi == M.PROFILE_TAB_ROI:
            return "個人資訊"
        if mode == "info" and current and roi == M.PROFILE_NAME_ROI:
            return current.name
        return ""

    def click(self, x: int, y: int) -> None:
        if self.mode == "list":
            for i, (at, _px, _label) in enumerate(P.TABS):
                if (x, y) == at:
                    self.tab = i
                    return
            for top, player in zip(TOPS, self._page_players()):
                if (x, y) == P.row_avatar(top):
                    self.mode, self.current = "dress", player
                    self.avatar_clicks += 1
        elif (x, y) == M.PROFILE_TAB:
            self.mode = "info"
        elif (x, y) == M.PROFILE_CLOSE:
            self.mode, self.current = "list", None

    def swipe(self, x1, y1, x2, y2, duration_ms) -> None:
        raise AssertionError("應該用 drag（停住再放開）")

    def drag(self, x, y1, y2) -> None:
        last = max(len(self.tabs[self.tab]) - len(TOPS), 0)
        if y2 < y1:  # 往下捲 3 列
            self.offset = min(self.offset + 3, last)
        else:
            self.offset = max(self.offset - (5 if y2 - y1 > 400 else 1), 0)

    def sleep(self, seconds: float) -> None:
        pass


def players(n: int, start: int = 0) -> list[Player]:
    return [Player(uid=str(300000000000 + i), name=f"族員{i}") for i in range(start, start + n)]
