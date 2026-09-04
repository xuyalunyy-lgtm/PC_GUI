# Generator API v2 接入与 legacy slots 迁移

## 交付树

```
out/
  ui_generated.h
  ui_hooks.h
  ui_manifest.json
  CMakeLists.txt
  pages/ui_page_<name>.{h,c}
  components/ui_component_<name>.{h,c}
  router/ui_router.{h,c}
  user/ui_user_hooks.{h,c}   # 仅首次生成
  dependencies/...
```

## 业务接入

1. 链接 `ui_generated` 静态库与 LVGL。
2. 在 `user/ui_user_hooks.c` 的 `ui_user_hooks_configure` 中填写回调与 `on_lifecycle`。
3. 调用：

```c
ui_project_hooks_t hooks = {0};
ui_user_hooks_configure(&hooks);
ui_router_t *router = ui_router_create(parent, &hooks, user_data);
```

4. 用枚举更新绑定字段：`ui_page_main_set_text(page, UI_PAGE_MAIN_TEXT_TITLE, "Hi");`
5. 销毁：`ui_router_destroy(router);`

多实例：为每个显示栈单独 `calloc` 一份 hooks + `ui_router_create`；页面状态在 router union 内，无文件级控件全局变量。

## Legacy slots 迁移

从 v1 覆盖到 v2 时，若旧 `.c` 中 USER SLOTS / LIFECYCLE / CUSTOM 区域非空，会导出到：

- `user/legacy_slots/<source>.c.txt`
- `user/legacy_slots/migration_report.json`

工具**不会**自动改写业务语义。请人工把逻辑搬到 `ui_user_hooks_configure` 或页面 hooks，再删除 legacy 导出。

## 强制 v1

```python
generate(spec, out, generator_api_version=1)
```

Qt 与 `lvgl_version != "9"` 默认保持 v1。
