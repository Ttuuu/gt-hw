import { createApp } from "vue";
import {
  ElAlert,
  ElButton,
  ElDescriptions,
  ElDescriptionsItem,
  ElDrawer,
  ElInput,
  ElLoading,
  ElOption,
  ElResult,
  ElSegmented,
  ElSelect,
  ElTag,
} from "element-plus";
import "element-plus/dist/index.css";

import App from "./App.vue";
import "./styles.css";

const app = createApp(App);
for (const component of [
  ElAlert,
  ElButton,
  ElDescriptions,
  ElDescriptionsItem,
  ElDrawer,
  ElInput,
  ElOption,
  ElResult,
  ElSegmented,
  ElSelect,
  ElTag,
]) {
  app.use(component);
}
app.use(ElLoading);
app.mount("#app");
