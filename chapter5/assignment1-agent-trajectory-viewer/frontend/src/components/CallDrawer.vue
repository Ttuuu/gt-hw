<script setup lang="ts">
import { computed } from "vue";

import { formatClock, formatDuration } from "../lib/trace";
import type { TraceCall } from "../types";

const props = defineProps<{
  call: TraceCall | null;
}>();

const emit = defineEmits<{
  close: [];
}>();

const visible = computed({
  get: () => Boolean(props.call),
  set: (value: boolean) => {
    if (!value) emit("close");
  },
});
</script>

<template>
  <el-drawer
    v-model="visible"
    size="min(680px, 92vw)"
    :title="call ? `${call.name} · 调用详情` : '调用详情'"
  >
    <template v-if="call">
      <div class="drawer-title">
        <div>
          <el-tag :type="call.status === 'error' ? 'danger' : 'success'">
            {{ call.status }}
          </el-tag>
          <span class="drawer-type">{{ call.type }}</span>
        </div>
        <strong>{{ formatDuration(call.durationMs) }}</strong>
      </div>

      <el-alert
        v-if="call.error"
        type="error"
        :closable="false"
        title="调用错误"
        :description="call.error"
        show-icon
      />

      <el-descriptions :column="1" border>
        <el-descriptions-item label="开始时间">
          {{ formatClock(call.startedAt) }} UTC
        </el-descriptions-item>
        <el-descriptions-item label="结束时间">
          {{ formatClock(call.endedAt) }} UTC
        </el-descriptions-item>
        <el-descriptions-item label="持续时长">
          {{ formatDuration(call.durationMs) }}
        </el-descriptions-item>
        <el-descriptions-item label="模型">
          {{ call.model || "—" }}
        </el-descriptions-item>
        <el-descriptions-item label="工具">
          {{ call.toolName || "—" }}
        </el-descriptions-item>
        <el-descriptions-item label="父调用">
          {{ call.parentId || "Turn 根节点" }}
        </el-descriptions-item>
      </el-descriptions>

      <section class="drawer-section">
        <h3>内容摘要</h3>
        <p>{{ call.summary }}</p>
      </section>

      <section class="drawer-section">
        <h3>调用内容</h3>
        <pre>{{ call.detail }}</pre>
      </section>
    </template>
  </el-drawer>
</template>
