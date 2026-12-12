<script setup lang="ts">
import { computed, onMounted, reactive, ref } from "vue";

import CallDrawer from "./components/CallDrawer.vue";
import SummaryCards from "./components/SummaryCards.vue";
import TimelineView from "./components/TimelineView.vue";
import {
  formatClock,
  formatDuration,
  getAvailableTypes,
  typeLabel,
} from "./lib/trace";
import type { TraceCall, TraceDocument, TraceFilters } from "./types";

const trace = ref<TraceDocument | null>(null);
const loading = ref(true);
const error = ref("");
const selectedCall = ref<TraceCall | null>(null);
const collapsedTurns = ref(new Set<string>());
const searchInput = ref("");
const filters = reactive<TraceFilters>({
  types: [],
  status: "all",
  query: "",
});

const availableTypes = computed(() =>
  trace.value ? getAvailableTypes(trace.value) : [],
);

const filteredDuration = computed(() => {
  if (!trace.value) return 0;
  if (!filters.query && filters.types.length === 0 && filters.status === "all") {
    return trace.value.session.durationMs;
  }
  return trace.value.calls
    .filter((call) => {
      if (filters.types.length && !filters.types.includes(call.type)) return false;
      if (filters.status === "error" && call.status !== "error") return false;
      if (filters.status === "completed" && call.status === "error") return false;
      const query = filters.query.trim().toLocaleLowerCase();
      return (
        !query ||
        `${call.name} ${call.summary} ${call.detail}`
          .toLocaleLowerCase()
          .includes(query)
      );
    })
    .reduce((sum, call) => sum + call.durationMs, 0);
});

onMounted(async () => {
  try {
    const response = await fetch(`${import.meta.env.BASE_URL}data/sample-trace.json`);
    if (!response.ok) {
      throw new Error(`HTTP ${response.status}`);
    }
    trace.value = (await response.json()) as TraceDocument;
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : String(cause);
  } finally {
    loading.value = false;
  }
});

function applySearch() {
  filters.query = searchInput.value;
}

function toggleTurn(turnId: string) {
  const next = new Set(collapsedTurns.value);
  if (next.has(turnId)) next.delete(turnId);
  else next.add(turnId);
  collapsedTurns.value = next;
}
</script>

<template>
  <div class="app-shell">
    <header class="hero">
      <div class="hero__content">
        <p class="eyebrow">CODEX · AGENT TRACE</p>
        <h1>Agent 对话调用轨迹</h1>
        <p class="hero__lede">
          把一次完整 Codex 对话展开为 Turn 泳道与调用瀑布图，定位模型思考和工具执行的真实耗时。
        </p>
      </div>
      <div
        v-if="trace"
        class="session-stamp"
      >
        <span>{{ trace.session.model || "unknown model" }}</span>
        <strong>{{ trace.session.id.slice(0, 18) }}</strong>
        <small>
          {{ formatClock(trace.session.startedAt) }} →
          {{ formatClock(trace.session.endedAt) }} UTC
        </small>
      </div>
    </header>

    <main v-loading="loading" class="main-content">
      <el-result
        v-if="error"
        icon="error"
        title="轨迹数据加载失败"
        :sub-title="error"
      />

      <template v-else-if="trace">
        <SummaryCards :trace="trace" />

        <section class="filter-bar">
          <div class="filter-bar__group">
            <span class="filter-label">调用类型</span>
            <el-select
              v-model="filters.types"
              multiple
              collapse-tags
              clearable
              placeholder="全部类型"
              class="type-select"
            >
              <el-option
                v-for="type in availableTypes"
                :key="type"
                :label="typeLabel(type)"
                :value="type"
              />
            </el-select>
          </div>
          <div class="filter-bar__group">
            <span class="filter-label">状态</span>
            <el-segmented
              v-model="filters.status"
              :options="[
                { label: '全部', value: 'all' },
                { label: '完成', value: 'completed' },
                { label: '失败', value: 'error' },
              ]"
            />
          </div>
          <div class="filter-bar__group filter-bar__group--search">
            <span class="filter-label">内容检索</span>
            <el-input
              v-model="searchInput"
              clearable
              placeholder="命令、工具、摘要或错误"
              @keyup.enter="applySearch"
              @clear="applySearch"
            >
              <template #append>
                <el-button @click="applySearch">搜索</el-button>
              </template>
            </el-input>
          </div>
          <div class="filter-result">
            <span>筛选调用耗时合计</span>
            <strong>{{ formatDuration(filteredDuration) }}</strong>
          </div>
        </section>

        <TimelineView
          :trace="trace"
          :filters="filters"
          :collapsed-turns="collapsedTurns"
          @select="selectedCall = $event"
          @toggle-turn="toggleTurn"
        />

        <section class="diagnostics">
          <div>
            <span>数据源</span>
            <strong>{{ trace.session.sourceName }}</strong>
          </div>
          <div>
            <span>模型调用</span>
            <strong>{{ trace.summary.modelCallCount }}</strong>
          </div>
          <div>
            <span>工具 / 子 Agent</span>
            <strong>{{ trace.summary.toolCallCount }}</strong>
          </div>
          <div>
            <span>解析异常 / 未知事件</span>
            <strong>
              {{ trace.diagnostics.malformedLineCount }} /
              {{ trace.diagnostics.unknownItemCount }}
            </strong>
          </div>
        </section>
      </template>
    </main>

    <CallDrawer :call="selectedCall" @close="selectedCall = null" />
  </div>
</template>
