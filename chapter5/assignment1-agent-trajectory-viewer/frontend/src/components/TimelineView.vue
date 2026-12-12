<script setup lang="ts">
import { computed } from "vue";

import {
  buildTimelineRows,
  callTone,
  createTicks,
  formatClock,
  formatDuration,
  typeLabel,
} from "../lib/trace";
import type { TraceCall, TraceDocument, TraceFilters } from "../types";

const props = defineProps<{
  trace: TraceDocument;
  filters: TraceFilters;
  collapsedTurns: Set<string>;
}>();

const emit = defineEmits<{
  select: [call: TraceCall];
  toggleTurn: [turnId: string];
}>();

const rows = computed(() => buildTimelineRows(props.trace, props.filters));
const rowsByCallId = computed(() => new Map(rows.value.map((row) => [row.call.id, row])));
const ticks = computed(() => createTicks(props.trace.session.durationMs, 5));

function turnRows(turnId: string) {
  return rows.value.filter((row) => row.call.turnId === turnId);
}

function isCollapsed(turnId: string): boolean {
  return props.collapsedTurns.has(turnId);
}
</script>

<template>
  <section class="timeline-panel">
    <div class="timeline-head">
      <div class="timeline-head__title">
        <span>调用时间轴</span>
        <small>UTC · 墙钟时间</small>
      </div>
      <div class="timeline-legend" aria-label="调用类型图例">
        <span><i class="legend-dot legend-dot--reasoning" />模型推理</span>
        <span><i class="legend-dot legend-dot--command" />Shell</span>
        <span><i class="legend-dot legend-dot--file" />文件变更</span>
        <span><i class="legend-dot legend-dot--response" />模型回答</span>
      </div>
    </div>

    <div class="timeline-scroll">
      <div class="timeline-axis">
        <div class="timeline-axis__label">Turn / 调用</div>
        <div class="timeline-axis__scale">
          <span
            v-for="tick in ticks"
            :key="tick"
            class="timeline-tick"
            :style="{ left: `${(tick / Math.max(trace.session.durationMs, 1)) * 100}%` }"
          >
            +{{ formatDuration(tick) }}
          </span>
        </div>
      </div>

      <article
        v-for="turn in trace.turns"
        :key="turn.id"
        class="turn-lane"
      >
        <header class="turn-header">
          <button
            class="turn-toggle"
            type="button"
            :aria-label="isCollapsed(turn.id) ? '展开本轮' : '折叠本轮'"
            @click="emit('toggleTurn', turn.id)"
          >
            {{ isCollapsed(turn.id) ? "▸" : "▾" }}
          </button>
          <div class="turn-title">
            <span class="turn-index">Turn {{ turn.ordinal }}</span>
            <strong>{{ turn.userMessage || "本轮对话" }}</strong>
          </div>
          <div class="turn-meta">
            <el-tag size="small" effect="plain">{{ turn.status }}</el-tag>
            <span>{{ formatDuration(turn.durationMs) }}</span>
          </div>
        </header>

        <template v-if="!isCollapsed(turn.id)">
          <div
            v-for="row in turnRows(turn.id)"
            :key="row.call.id"
            class="call-row"
            :class="{
              'call-row--error': row.call.status === 'error',
              'call-row--child': row.depth > 0,
            }"
            data-testid="call-row"
            role="button"
            tabindex="0"
            @click="emit('select', row.call)"
            @keydown.enter="emit('select', row.call)"
          >
            <div class="call-label">
              <span class="call-type">
                <i
                  class="legend-dot"
                  :class="`legend-dot--${callTone(row.call.type)}`"
                />
                {{ typeLabel(row.call.type) }}
              </span>
              <span class="call-name">{{ row.call.name }}</span>
              <small>
                {{ row.call.summary }}
                <template v-if="row.call.detail && row.call.detail !== row.call.summary">
                  · {{ row.call.detail.slice(0, 120) }}
                </template>
              </small>
            </div>
            <div class="call-track">
              <span class="track-line" />
              <button
                class="call-bar"
                :class="[
                  `call-bar--${callTone(row.call.type)}`,
                  row.call.status === 'error' ? 'call-bar--error' : '',
                ]"
                type="button"
                :style="{
                  left: `${row.offsetPercent}%`,
                  width: `${row.widthPercent}%`,
                }"
                :title="`${row.call.summary} · ${formatDuration(row.call.durationMs)}`"
                @click.stop="emit('select', row.call)"
              >
                <span>{{ formatDuration(row.call.durationMs) }}</span>
              </button>
            </div>
            <div class="call-time">
              <strong>{{ formatClock(row.call.startedAt) }}</strong>
              <span>{{ formatDuration(row.call.durationMs) }}</span>
            </div>
          </div>
          <div
            v-if="!turnRows(turn.id).length && !isCollapsed(turn.id)"
            class="turn-empty"
          >
            当前筛选条件下本轮没有调用
          </div>
        </template>
      </article>

      <div
        v-if="!rows.length"
        class="timeline-empty"
      >
        当前筛选条件下没有调用
      </div>
    </div>
  </section>
</template>
