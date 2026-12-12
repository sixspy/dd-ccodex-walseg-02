"""切口 02 · 页型 0xa2。"""

CUT_ID = 2
PAGE_TYPE = 0xa2
SLUG = 'len_past_page'
TITLE = '记录长度越出页界'
SYMPTOM = 'TLV 声明长度穿出 512 页仍写入正式册'
H3_AXIS = "拒页 vs 隔离页卷"

# 实验台选定甲路径：单条声明长度穿出页界，整页连坐作废，正式段卷零增。
SELECTED_PATH = "whole_page_reject"
SELECTED_PATH_LABEL = "甲路径 · 整页连坐作废"


def wired() -> bool:
    return True
