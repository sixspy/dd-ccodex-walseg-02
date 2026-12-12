window.WalsegSegmentDeck = {
  name: "WalsegSegmentDeck",
  props: { volumes: Array, segments: Array, board: Object, selectedVol: String },
  emits: ["select-vol"],
  methods: {
    healthClass() {
      const state = this.board && this.board.slot_health ? this.board.slot_health.state : "";
      if (state === "ok") return "tag-ok";
      if (state === "empty") return "muted";
      return "tag-bad";
    },
    healthText() {
      const h = this.board && this.board.slot_health;
      if (!h) return "页槽状态未知";
      return h.label + (h.detail ? " · " + h.detail : "");
    },
  },
  template: `
  <section class="panel">
    <h2>段卷与段文件</h2>
    <p class="muted">512 字节页为最小寻址单位；正式段与混收段分开展示。</p>
    <div class="form-row">
      <label>段卷
        <select :value="selectedVol" @change="$emit('select-vol', $event.target.value)">
          <option v-for="v in volumes" :key="v.vol_key" :value="v.vol_key">{{ v.vol_key }} · 分片 {{ v.shard_id }}</option>
        </select>
      </label>
    </div>
    <div v-if="board" class="slot-health" :class="healthClass()">
      <strong>页槽健康条：</strong><span>{{ healthText() }}</span>
    </div>
    <p v-if="board" class="muted">
      已用 {{ board.used_pages }}/{{ board.quota_pages }} 页 · 余量 {{ board.headroom_pages }} 页
      · 越界隔离 {{ board.overflow_quarantine_rows }} 行 · 口径 {{ board.policy }}
    </p>
    <table v-if="segments.length">
      <thead><tr><th>段号</th><th>epoch</th><th>好页</th><th>拒页</th><th>字节</th><th>状态</th><th>路径标签</th></tr></thead>
      <tbody>
        <tr v-for="s in segments" :key="s.seg_no">
          <td>{{ s.seg_no }}</td><td>{{ s.epoch }}</td><td>{{ s.page_count }}</td>
          <td>{{ s.rejected_pages }}</td><td>{{ s.byte_size }}</td>
          <td>{{ s.formal_status }}</td><td>{{ s.path_label }}</td>
        </tr>
      </tbody>
    </table>
    <p v-else class="muted">该卷尚无段文件，请先投喂字节。</p>
    <p class="muted">页宽固定 512 字节；段号与 epoch 列仅反映最近元数据，不代表回放已完成。</p>
    <p class="muted">混收段 formal_status 为 mixed 时，看板须与隔离廊条目数交叉核对。</p>
  </section>`
};
