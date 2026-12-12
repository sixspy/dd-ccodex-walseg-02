window.WalsegIngestLane = {
  name: "WalsegIngestLane",
  props: { volumes: Array, selectedVol: String, lastJob: Object },
  emits: ["ingested"],
  data() { return { sourceName: "", strictCrc: true, busy: false, message: "" }; },
  methods: {
    verdictLabel(outcome) {
      if (!outcome) return "";
      if (outcome.state === "rejected_overflow") return "越界整页连坐作废 · 正式段卷零增";
      if (outcome.state === "duplicate_ignored") return "重复内容已忽略";
      if (outcome.state === "quota_rejected") return "配额不足已拒绝";
      return "已入账";
    },
    verdictClass(outcome) {
      if (!outcome) return "";
      if (outcome.state === "done") return "tag-ok";
      return "tag-bad";
    },
    async submit(ev) {
      const file = this.$refs.file.files[0];
      if (!file) { this.message = "请选择段文件"; return; }
      const fd = new FormData();
      fd.append("vol_key", this.selectedVol);
      fd.append("source_name", this.sourceName || file.name);
      fd.append("strict_crc", this.strictCrc ? "true" : "false");
      fd.append("file", file);
      this.busy = true;
      this.message = "";
      try {
        const res = await fetch("/api/ingest/upload", { method: "POST", body: fd, credentials: "include" });
        const data = await res.json();
        if (!data.ok) { this.message = data.message || "投喂失败"; return; }
        this.message = "作业 " + data.outcome.job_key + " 完成 · " + this.verdictLabel(data.outcome);
        this.$emit("ingested", data.outcome);
      } finally { this.busy = false; }
    }
  },
  template: `
  <section class="panel">
    <h2>字节投喂</h2>
    <p class="muted">仅接受页长整数倍的原始段；CRC 严检开启时畸形页进入隔离廊。</p>
    <div class="form-row">
      <label>源名<input v-model="sourceName" placeholder="如 WS-LEN-02"/></label>
      <label>严检 CRC<input type="checkbox" v-model="strictCrc"/></label>
      <label>段文件<input type="file" ref="file"/></label>
      <button class="btn" :disabled="busy" @click="submit">开始投喂</button>
    </div>
    <p v-if="message" class="muted">{{ message }}</p>
    <div v-if="lastJob" class="slot-health" :class="verdictClass(lastJob)">
      <strong>最近作业：</strong>{{ lastJob.job_key }} · 好页 {{ lastJob.good_pages }} / 坏页 {{ lastJob.bad_pages }}
      · {{ verdictLabel(lastJob) }}
      <div class="muted" v-if="lastJob.detail">{{ lastJob.detail }}</div>
    </div>
    <ul class="muted" style="margin-top:10px;padding-left:18px">
      <li>段文件须为 512 字节整数倍，否则上传直接被拒。</li>
      <li>任一条 TLV 声明长度穿出页界时，该页整页连坐作废，正式段卷零增。</li>
      <li>严检 CRC 开启时单页校验失败会记入隔离廊。</li>
      <li>配额按好页递增，超限时段卷将拒绝新投喂。</li>
    </ul>
  </section>`
};
