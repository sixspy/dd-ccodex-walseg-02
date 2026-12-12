"""页内 TLV 扫描与序列化。

唯一越界口径见 :mod:`walseg.wal.policy`：一条 TLV 的声明长度只要穿出
本页 TLV 区（页脚 CRC 之前），整页记录连坐作废。这里绝不返回半截记录，
也绝不用 Python 切片静默截断载荷。
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

from walseg.wal.constants import FOOTER_CRC_OFFSET, HEADER_SIZE, MAX_TLV_PAYLOAD


@dataclass(slots=True)
class TlvRecord:
    rtype: int
    payload: bytes
    offset: int


class TlvError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        *,
        offset: int | None = None,
        declared: int | None = None,
        available: int | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details: dict[str, int] = {}
        if offset is not None:
            self.details["offset"] = offset
        if declared is not None:
            self.details["declared_length"] = declared
        if available is not None:
            self.details["available_bytes"] = available


def iter_records(page: bytes, start: int = HEADER_SIZE) -> list[TlvRecord]:
    """按页内游标解析 TLV。

    任何一条记录声明长度穿出页界都立即抛 ``LEN_PAST_PAGE``，调用方不得
    保留此前已解析出的前缀记录——整页连坐作废。页尾零填充（type=0 且
    length=0）视为记录区结束，不生成伪记录。
    """
    records: list[TlvRecord] = []
    off = start
    while off + 3 <= FOOTER_CRC_OFFSET:
        rtype = page[off]
        (length,) = struct.unpack_from("<H", page, off + 1)
        if rtype == 0x00 and length == 0:
            # 定长页剩余空间以零填充，不是一条零长记录。
            break
        available = FOOTER_CRC_OFFSET - (off + 3)
        if length > MAX_TLV_PAYLOAD:
            raise TlvError(
                "LEN_PAST_PAGE",
                f"记录声明长度 {length} 超出页内容量 {MAX_TLV_PAYLOAD}（偏移 {off}）",
                offset=off,
                declared=length,
                available=available,
            )
        end = off + 3 + length
        if end > FOOTER_CRC_OFFSET:
            raise TlvError(
                "LEN_PAST_PAGE",
                f"记录声明长度 {length} 穿出页界：偏移 {off} 起仅剩 {available} 字节",
                offset=off,
                declared=length,
                available=available,
            )
        payload = bytes(page[off + 3 : end])
        records.append(TlvRecord(rtype=rtype, payload=payload, offset=off))
        off = end
    return records


def pack_record(rtype: int, payload: bytes) -> bytes:
    if len(payload) > MAX_TLV_PAYLOAD:
        raise TlvError("LEN_PAST_PAGE", "载荷过长", declared=len(payload))
    return bytes([rtype & 0xFF]) + struct.pack("<H", len(payload)) + payload


def records_byte_size(records: list[tuple[int, bytes]]) -> int:
    total = 0
    for _rtype, payload in records:
        total += 3 + len(payload)
    return total
