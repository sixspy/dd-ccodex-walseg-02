window.WalsegVolumeBoard = {
  name: "WalsegVolumeBoard",
  props: { cards: Array },
  methods: {
    quotaLabel(card) {
      if (!window.WalsegFormat) return card.used_pages + "/" + card.quota_pages;
      return window.WalsegFormat.formatQuota(card.used_pages, card.quota_pages);
    },
    stateClass(card) {
      const ratio = card.quota_pages ? card.used_pages / card.quota_pages : 0;
      if (ratio >= 1) return "tag-bad";
      if (ratio >= 0.85) return "tag-warn";
      return "tag-ok";
    },
    healthClass(card) {
      const st = card.slot_health && card.slot_health.state;
      if (st === "ok") return "tag-ok";
      if (st === "empty") return "muted";
      return "tag-bad";
    },
    healthText(card) {
      const h = card.slot_health;
      if (!h) return "页槽状态未知";
      return h.label + (h.detail ? " · " + h.detail : "");
    },
  },
  template: `
  <section class="panel">
    <h2>段卷配额看板</h2>
    <div class="fault-grid">
      <div v-for="c in cards" :key="c.vol_key" class="fault-card">
        <strong>{{ c.vol_key }}</strong>
        <div class="muted">分片 {{ c.shard_id }} · {{ c.status }}</div>
        <div :class="stateClass(c)">{{ quotaLabel(c) }}</div>
        <div :class="healthClass(c)">页槽健康条：{{ healthText(c) }}</div>
        <div class="muted">段 {{ c.segment_count }} · 隔离 {{ c.quarantine_rows }}</div>
        <div class="muted" v-if="c.overflow_quarantine_rows">越界隔离 {{ c.overflow_quarantine_rows }} 行 · 口径 {{ c.policy }}</div>
        <div class="muted">{{ c.note }}</div>
      </div>
    </div>
  </section>`,
};
