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

"""「上傳讀取結果」：把本機還沒上傳的家族成員與深淵排行結果上傳。

上傳失敗時本機結果保留，下次再執行這個任務即可；不用重新讀取。
不 import AgentServer（理由同 members_runner.py）。
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from maa.context import Context
from maa.custom_action import CustomAction

import local_results as store
from kumi_reader import log
from kumi_reader.api import ApiError
from kumi_reader.session import Session, project_root, start_session
from members_flow import MembersResult
from members_flow import build_upload as build_members_upload
from prep_flow import build_upload as build_prep_upload


def upload_all(root: Path, now: datetime | None = None) -> bool:
    data_dir = root / "data"
    progress = store.load_members(data_dir)
    members_pending = progress is not None and progress["pending"] and bool(progress["members"])
    abyss = store.load_abyss(data_dir)
    prep = store.load_prep(data_dir)
    if not members_pending and abyss is None and prep is None:
        log.warn("本機沒有還沒上傳的讀取結果。請先執行「讀取家族成員」「讀取深淵排行」或「讀取備戰」。")
        return False
    ok = True
    if members_pending:
        session = start_session("members", root)
        ok = session is not None and upload_members(session, progress) and ok
    if abyss is not None or prep is not None:
        # 備戰與深淵排行共用「深淵排行」的金鑰綁定
        session = start_session("abyss", root)
        if abyss is not None:
            ok = session is not None and upload_abyss(session, abyss) and ok
        if prep is not None:
            ok = session is not None and upload_prep(session, prep, now) and ok
    return ok


def upload_members(session: Session, progress: dict) -> bool:
    result = MembersResult(expected=progress["expected"], members=progress["members"], complete=progress["complete"])
    batch_id = progress["batchId"]
    body = build_members_upload(result, batch_id)
    log.info(f"上傳家族成員：{len(result.members)} / {result.expected} 人" + ("（已讀完）" if result.complete else "（未讀完）"))
    try:
        try:
            res = session.api.upload_member_batch(body)
        except ApiError as err:
            if batch_id is None or err.status not in (404, 409):
                raise
            # 先前的批次已完成或不存在：改為新批次
            body.pop("batchId")
            res = session.api.upload_member_batch(body)
    except ApiError as err:
        log.error(f"{err.describe()} 讀取結果仍保留在本機，可以稍後再執行「上傳讀取結果」。")
        return False

    if res["status"] == "incomplete":
        progress.update(batchId=res["batchId"], pending=False)
        store.save_members(session.data_dir, progress)
        log.warn("這次上傳的是未讀完的結果，不會把沒讀到的人標為離開。補讀後再上傳會接續同一批次。")
    else:
        store.clear_members(session.data_dir)
    log.success(
        f"已上傳家族成員：實讀 {res['readCount']} / 應讀 {res['expectedCount']} 人；"
        f"新成員 {res['newMembers']}、改名 {res['renamed']}、重新入族 {res['rejoined']}、"
        f"標為離開 {res['markedLeft']}、讀不出暱稱 {res['nameUnreadable']}。"
    )
    if res.get("countMismatch"):
        log.warn("實讀人數與應讀人數不符，請到網站確認。")
    return True


def upload_abyss(session: Session, saved: dict) -> bool:
    try:
        current = session.api.current_abyss_batch()
    except ApiError as err:
        log.error(f"{err.describe()} 讀取結果仍保留在本機，可以稍後再執行「上傳讀取結果」。")
        return False
    if current["periodStart"] != saved["periodStart"]:
        # 上傳時才決定批次歸屬：跨週期上傳會把舊排行算進新週期，所以不上傳
        store.clear_abyss(session.data_dir)
        log.error(
            f"本機的深淵排行是 {saved['periodStart']} 起的深淵週期讀到的，現在已是 {current['periodStart']} 起的週期，"
            "無法上傳，已捨棄這份結果。"
        )
        return False
    batch_id = current.get("batchId")
    body = dict(saved["body"])
    if batch_id:
        body["batchId"] = batch_id
        log.info(f"本週期有未完成的批次（讀到第 {current.get('lastRank')} 名），這次的結果會接續合併。")
    log.info(f"上傳深淵排行：{len(body['rows'])} 名。")
    try:
        try:
            res = session.api.upload_abyss_batch(body)
        except ApiError as err:
            if batch_id is None or err.status not in (404, 409):
                raise
            # 先前的批次已完成或不屬於本週期：改為本週期的新批次（或重跑）
            body.pop("batchId")
            res = session.api.upload_abyss_batch(body)
    except ApiError as err:
        log.error(f"{err.describe()} 讀取結果仍保留在本機，可以稍後再執行「上傳讀取結果」。")
        return False

    store.clear_abyss(session.data_dir)
    if res["status"] == "incomplete":
        log.warn("這次上傳的是沒讀完的排行。下一個週五 20:00（排行清空）前再讀一次並上傳，會接續同一批次。")
    log.success(
        f"已上傳深淵排行（{res['periodStart']} 起的深淵週期）：新增 {res['inserted']} 列、取代 {res['replaced']} 列；"
        f"對上 {res['matched']}、對不到 {res['unmatched']}、有疑義 {res['ambiguous']}。請到網站「深淵審核」確認。"
    )
    if res.get("skippedConfirmed"):
        log.info(f"已確認的 {res['skippedConfirmed']} 列沒有變更。")
    return True


def upload_prep(session: Session, saved: dict, now: datetime | None = None) -> bool:
    period = store.prep_period_start(now or datetime.now(timezone.utc))
    if saved["periodStart"] != period:
        # 備戰榜每週日 07:00 更新：跨週上傳會把上週的備戰算進這週，所以不上傳
        store.clear_prep(session.data_dir)
        log.error(
            f"本機的備戰是 {saved['periodStart']} 那場深淵的，現在已換週（算 {period} 那場），無法上傳，已捨棄這份結果。"
        )
        return False
    body = build_prep_upload(saved["tabs"], saved["periodStart"])
    log.info(f"上傳備戰：三個分頁都有成績的 {len(body['uids'])} 人。")
    try:
        res = session.api.upload_prep_batch(body)
    except ApiError as err:
        if err.status == 409:
            store.clear_prep(session.data_dir)
            log.error(f"{err.describe()} 已捨棄這份結果。")
            return False
        log.error(f"{err.describe()} 讀取結果仍保留在本機，可以稍後再執行「上傳讀取結果」。")
        return False
    store.clear_prep(session.data_dir)
    log.success(
        f"已上傳備戰（{res['periodStart']} 那場深淵）：這次新記下 {res['newlyRecorded']} 人，這週共 {res['totalRecorded']} 人；"
        f"深淵名單自動勾選完成備戰 {res['rowsMarked']} 列。"
    )
    if not body["complete"]:
        log.warn("這次的備戰沒有讀完（或有人 UID 讀不出來），沒讀到的人之後再讀一次並上傳即可。")
    return True


class UploadAction(CustomAction):
    """上傳本機還沒上傳的讀取結果。"""

    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        return upload_all(project_root())
