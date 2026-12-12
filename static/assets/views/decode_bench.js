window.WalsegDecodeBench = {
  name: "WalsegDecodeBench",
  props: { faults: Array },
  data() { return { pages: [], summary: null, truncated: false, busy: false }; },
  methods: {
    async preview() {
      const file = this.$refs.sample.files[0];
      if (!file) return;
      const fd = new FormData(); fd.append("file", file);
      this.busy = true;
      try {
        const res = await fetch("/api/decode/preview", { method: "POST", body: fd, credentials: "include" });
        const data = await res.json();
        this.pages = data.pages || [];
        this.summary = data.summary || null;
        this.truncated = !!data.truncated;
      } finally { this.busy = false; }
    },
    statusClass(p) {
      const st = p.slot_health && p.slot_health.state;
      return st === "ok" ? "tag-ok" : "tag-bad";
    },
    healthClass() {
      const st = this.summary && this.summary.slot_health ? this.summary.slot_health.state : "";
      return st === "ok" ? "tag-ok" : "tag-bad";
    },
  },
  template: `
  <section class="panel">
    <h2>解码预览与页型故障表</h2>
    <div class="form-row">
      <label>样本页文件<input type="file" ref="sample"/></label>
      <button class="btn" :disabled="busy" @click="preview">扫页预览</button>
    </div>
    <div v-if="summary" class="slot-health" :class="healthClass()">
      <strong>页槽健康条：</strong>
      <span>{{ summary.slot_health.label }} · 共 {{ summary.total_pages }} 页，拒 {{ summary.rejected_pages }} 页，越界 {{ summary.overflow_pages }} 页（口径：{{ summary.policy_label }}）</span>
    </div>
    <p v-if="truncated" class="muted">样本页数较多，仅展示前若干页；健康条统计仍覆盖全部页。</p>
    <div class="grid-two">
      <div>
        <h3 class="muted">扫页结果</h3>
        <div v-for="p in pages" :key="p.index" class="theme-line-2" style="margin-bottom:8px">
          <span :class="statusClass(p)">#{{ p.index }}</span>
          <span v-if="p.ok"> LSN {{ p.lsn }} · 记录 {{ p.records.length }} · {{ p.slot_health.label }}</span>
          <span v-else> {{ p.error_code }} · {{ p.slot_health.label }}<template v-if="p.slot_health.detail">（{{ p.slot_health.detail }}）</template></span>
        </div>
      </div>
      <div>
        <h3 class="muted">登记故障</h3>
        <div class="fault-grid">
          <div v-for="f in faults" :key="f.slug" class="fault-card">
            <strong>{{ f.cut_id }}. {{ f.title }}</strong><br/>
            <span class="muted">页型 0x{{ f.page_type.toString(16) }} · {{ f.wired ? '已接' : '空桩' }}</span>
            <div v-if="f.selected_path_label" class="tag-ok">{{ f.selected_path_label }}</div>
          </div>
        </div>
      </div>
    </div>
    <p class="muted">扫页预览不上账，仅供值班对照 TLV 偏移与错误码。</p>
    <p class="muted">页型故障表通过页型登记表发现，与 ribwave 文件名扫描机制不同。</p>
  </section>`
};
