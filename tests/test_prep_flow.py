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

"""讀取備戰：三個分頁都有成績的人算完成備戰（decisions.md 第 23 節「備戰讀取」）。"""
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pytest
import responses
from PIL import Image

import local_results as store
import prep_flow as P
from fake_prep import FakePrep, Player, players
from prep_runner import read_prep
from upload_runner import upload_all

URL = "https://api.example.org"
KEY = "kumi_abcd1234_" + "A" * 43
WHOAMI = {"keyName": "辦公室電腦", "holderDiscordId": "1" * 18, "program": "abyss", "boundAt": None}
SAT = datetime(2026, 10, 31, 4, 0, tzinfo=timezone.utc)  # 10/31（六）12:00 台灣時間：算 10/30 那場
SAMPLES = Path(__file__).resolve().parents[1] / "samples"


def three_tabs() -> list[list[Player]]:
    everyone = players(12)
    return [everyone[:10], everyone[2:12], everyone[:4] + everyone[5:11]]


def test_reads_all_tabs_and_keeps_people_found_in_all_three():
    game = FakePrep(three_tabs())
    result = P.PrepReader(game).run()
    assert result.stop_reason is None
    assert [len(t.entries) for t in result.tabs] == [10, 10, 10]
    assert all(t.complete for t in result.tabs) and result.complete
    assert [e.rank for e in result.tabs[0].entries] == list(range(1, 11))
    # 0～3、5～9 三個分頁都有（4 不在切西瓜，0、1 不在收集金幣，10、11 不在消滅蝙蝠）
    assert result.prepared_uids() == [str(300000000000 + i) for i in (2, 3, 5, 6, 7, 8, 9)]
    # 後兩個分頁同名同職位的人沿用 UID：只點開第一次出現的 12 人
    assert game.avatar_clicks == 12


def test_same_name_in_one_tab_is_opened_each_time():
    a, b = Player("300000000001", "同名"), Player("300000000002", "同名")
    game = FakePrep([[a, b], [a], [b]])
    result = P.PrepReader(game).run()
    assert [e.uid for e in result.tabs[0].entries] == [a.uid, b.uid]
    # 第二、三個分頁的「同名」對到兩個 UID，不能沿用，要點開
    assert game.avatar_clicks == 4
    assert result.prepared_uids() == []


def test_unreadable_uid_is_kept_as_failure():
    tabs = three_tabs()
    tabs[0][0] = Player(tabs[0][0].uid, tabs[0][0].name, readable=False)
    result = P.PrepReader(FakePrep(tabs)).run()
    assert result.failed >= 1 and not result.complete


def test_stops_when_not_on_prep_page():
    result = P.PrepReader(FakePrep(three_tabs(), on_page=False)).run()
    assert not result.tabs
    assert "備戰副本" in result.stop_reason


def test_build_upload_needs_all_three_tabs():
    tabs = [
        {"name": "消滅蝙蝠", "complete": True, "entries": [{"uid": "300000000001"}, {"uid": "300000000002"}]},
        {"name": "收集金幣", "complete": True, "entries": [{"uid": "300000000001"}, {"uid": None}]},
    ]
    body = P.build_upload(tabs, "2026-10-30")
    assert body == {"periodStart": "2026-10-30", "uids": [], "complete": False, "tabCounts": [2, 2]}
    tabs.append({"name": "切西瓜", "complete": True, "entries": [{"uid": "300000000001"}]})
    body = P.build_upload(tabs, "2026-10-30")
    assert body["uids"] == ["300000000001"] and not body["complete"]  # 有人 UID 讀不出來


def test_prep_period_follows_sunday_0700():
    tw = lambda *a: datetime(*a, tzinfo=timezone.utc)  # noqa: E731
    assert store.prep_period_start(tw(2026, 10, 24, 23, 0)) == "2026-10-30"  # 10/25（日）07:00
    assert store.prep_period_start(tw(2026, 10, 30, 13, 30)) == "2026-10-30"  # 10/30（五）21:30
    assert store.prep_period_start(tw(2026, 10, 31, 22, 59)) == "2026-10-30"  # 11/1（日）06:59
    assert store.prep_period_start(tw(2026, 10, 31, 23, 0)) == "2026-11-06"  # 11/1（日）07:00


def make_root(tmp_path):
    (tmp_path / ".env").write_text(f"KUMI_API_URL={URL}\nKUMI_READER_KEY={KEY}\n", encoding="utf-8")
    return tmp_path


def test_rereading_reuses_known_uids_and_keeps_previous(tmp_path):
    data = tmp_path / "data"
    assert read_prep(FakePrep(three_tabs()), data, now=SAT)
    first = store.load_prep(data)
    assert first["periodStart"] == "2026-10-30" and len(first["tabs"]) == 3
    game = FakePrep(three_tabs())
    assert read_prep(game, data, now=SAT)
    assert game.avatar_clicks == 0  # 同一週先前讀過的人不再點開
    assert P.build_upload(store.load_prep(data)["tabs"], "2026-10-30")["uids"] == P.build_upload(first["tabs"], "2026-10-30")["uids"]


@responses.activate
def test_upload_sends_people_in_all_three_tabs(tmp_path):
    root = make_root(tmp_path)
    read_prep(FakePrep(three_tabs()), root / "data", now=SAT)
    responses.get(f"{URL}/api/reader/whoami", json=WHOAMI)
    upload = responses.post(
        f"{URL}/api/reader/prep-batches",
        json={"periodStart": "2026-10-30", "received": 7, "newlyRecorded": 7, "totalRecorded": 7, "rowsMarked": 5},
    )
    assert upload_all(root, now=SAT)
    request = upload.calls[0].request
    assert request.headers["X-Kumi-Program"] == "abyss"
    import json

    body = json.loads(request.body)
    assert body["periodStart"] == "2026-10-30" and len(body["uids"]) == 7 and body["complete"]
    assert body["tabCounts"] == [10, 10, 10]
    assert store.load_prep(root / "data") is None


@responses.activate
def test_prep_from_last_week_is_discarded(tmp_path, capsys):
    root = make_root(tmp_path)
    read_prep(FakePrep(three_tabs()), root / "data", now=SAT)
    responses.get(f"{URL}/api/reader/whoami", json=WHOAMI)
    sunday = datetime(2026, 11, 1, 0, 0, tzinfo=timezone.utc)  # 11/1（日）08:00 已換週
    assert not upload_all(root, now=sunday)
    assert len(responses.calls) == 1  # 沒有上傳
    assert store.load_prep(root / "data") is None
    assert "無法上傳" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("bat-top", [159, 275, 396, 518, 640, 761, 883]),
        ("bat-p2", [231, 352, 474, 596, 717, 839]),
        ("melon-bottom", [159, 269, 391, 513, 634, 756, 878]),
    ],
)
def test_finds_rows_on_real_screenshots(name, expected):
    path = SAMPLES / f"prep-{name}.png"
    if not path.exists():
        pytest.skip("沒有實機截圖（samples/ 不提交）")
    image = np.asarray(Image.open(path).convert("RGB"))[:, :, ::-1]
    assert P.find_row_tops(image) == expected


def test_tab_names_change_every_week():
    game = FakePrep(three_tabs(), labels=("跳跳樂", "打地鼠", ""))
    result = P.PrepReader(game).run()
    assert result.complete
    assert [t.name for t in result.tabs] == ["跳跳樂", "打地鼠", None]
    assert [t.label for t in result.tabs] == ["第 1 個分頁「跳跳樂」", "第 2 個分頁「打地鼠」", "第 3 個分頁"]
    assert len(result.prepared_uids()) == 7


def test_rereading_matches_tabs_by_position_not_name(tmp_path):
    data = tmp_path / "data"
    assert read_prep(FakePrep(three_tabs(), labels=("跳跳樂", "打地鼠", "切西瓜")), data, now=SAT)
    # 第二次讀到的名稱差一個字，仍以順序合併
    assert read_prep(FakePrep(three_tabs(), labels=("跳跳乐", "打地鼠", "切西瓜")), data, now=SAT)
    saved = store.load_prep(data)
    assert [t["index"] for t in saved["tabs"]] == [0, 1, 2]
    assert [len(t["entries"]) for t in saved["tabs"]] == [10, 10, 10]


def test_merges_result_saved_by_v050(tmp_path):
    data = tmp_path / "data"
    assert read_prep(FakePrep(three_tabs()), data, now=SAT)
    old = store.load_prep(data)
    legacy = [{k: v for k, v in t.items() if k != "index"} for t in old["tabs"]]  # v0.5.0 沒有 index
    legacy[2]["entries"].append({"rank": 11, "name": "舊結果才有", "role": "豪傑", "uid": "300000000099"})
    store.save_prep(data, legacy, SAT)
    game = FakePrep(three_tabs())
    assert read_prep(game, data, now=SAT)
    assert game.avatar_clicks == 0
    saved = store.load_prep(data)
    assert [t["index"] for t in saved["tabs"]] == [0, 1, 2]
    assert "300000000099" in {e["uid"] for e in saved["tabs"][2]["entries"]}
