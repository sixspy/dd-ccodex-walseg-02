# WAL 段实验室 · walseg

## 所属领域

- **领域**：系统与存储
- **子方向**：畸形字节流对抗编解码
- **场景**：数据库 WAL 段文件（512 字节定长页、TLV 变长记录、页脚 CRC）

## 一键起栈

```bash
docker compose up -d --build
```

浏览器访问 `http://127.0.0.1:15412/`。

环境变量：`WALSEG_DB` 默认 `data/walseg.sqlite`（容器内为 `/data/walseg.sqlite`）。

## 开发自检

```bash
set PYTHONPATH=backend
set WALSEG_DB=data/walseg.sqlite
set WALSEG_FIXTURES=fixtures
uvicorn walseg.app:app --port 15411
pytest -q
python scripts/count_loc.py
```

## 登录

- 账号：`walseg01`
- 密码：`walseg01`

## 主链路

段卷列表 → 字节投喂 → TLV 解码预览 → 回放日志册。页级畸形由编解码层拒收或隔离，正式段与隔离廊分册记账。

## 切口 02 · 记录长度越出页界（walseg-02）

唯一口径：**甲路径 · 整页连坐作废**（`walseg.wal.policy.PAGE_OVERFLOW_POLICY = "whole_page_reject"`）。

- 同一页内只要任意一条 TLV 的**声明长度**穿出页界（页脚 CRC 之前），该页所有记录连坐作废；
  解码器绝不返回前缀半截记录。
- 越界页贡献「零条正式记录」：不切段、不增 `used_pages`、不落任何半截条目；整页原始
  512 字节进入隔离廊独立计数留证（`quarantine_rows.error_code = LEN_PAST_PAGE`）。
- 同批中边界合规且解码通过的其它页照常入正式段卷（连坐单位是「页」，不是「批」）。
- 解码预览、正式段卷账实、页槽健康条三处共用同一常量，越界记录在这三处都必须显示为异常，
  不得出现「页内齐套」的假绿。
- 同一段卷重复/并发投喂同一内容只入账一次（内容哈希唯一索引 + 单事务）。
- 越界 TLV 风暴下扫描与投喂均为流式，内存峰值恒为单页 `PAGE_SIZE`，不随段长增长。

复现样本：`fixtures/pages/page_len_past_page.bin`（单页越界）、
`fixtures/seg_len_past_page.bin`（合规页 + 越界页两页段）。
