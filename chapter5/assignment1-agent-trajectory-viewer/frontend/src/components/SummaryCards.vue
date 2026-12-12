<script setup lang="ts">
import { computed } from "vue";

import { formatDuration } from "../lib/trace";
import type { TraceDocument } from "../types";

const props = defineProps<{
  trace: TraceDocument;
}>();

const cards = computed(() => [
  {
    label: "总运行时长",
    value: formatDuration(props.trace.session.durationMs),
    accent: "duration",
  },
  {
    label: "对话轮次",
    value: String(props.trace.summary.turnCount),
    accent: "turn",
  },
  {
    label: "调用总数",
    value: String(props.trace.summary.callCount),
    accent: "call",
  },
  {
    label: "失败调用",
    value: String(props.trace.summary.errorCount),
    accent: "error",
  },
]);
</script>

<template>
  <section class="summary-grid" aria-label="轨迹汇总">
    <article
      v-for="card in cards"
      :key="card.label"
      class="summary-card"
      :class="`summary-card--${card.accent}`"
    >
      <span class="summary-card__label">{{ card.label }}</span>
      <strong class="summary-card__value">{{ card.value }}</strong>
    </article>
  </section>
</template>
