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

多实例：每个显示栈持有独立 hooks 和 router；router 只保留一个活动页面的 LVGL 对象树，其他页面只保存回页状态。若需要应用预分配路由内存，使用 `ui_router_storage_size()`、`ui_router_storage_alignment()` 和 `ui_router_init_in_place()`，结束后调用 `ui_router_deinit()`。这不免除 LVGL 对象和可变内容自己的堆开销。

## 嵌入式资源预算

- v2 的共用样式与 Grid 描述放入只读数据。动态 setter 仍可覆盖样式，页面生命周期、回页行为和外部接口不变。文本快照只扫描缓存容量内所需的字节，超限时仍按 UTF-8 字符边界截断。
- 两个宏默认都是 256 字节（含结尾 NUL）：`UI_PAGE_RUNTIME_TEXT_CAPACITY` 每个可保留文本的控件各占一份；`UI_CONTROL_TEXT_CAPACITY` 用于外部文本控制缓存。可按实际设备需求配置，但前者过小会截断回页内容，后者过小会拒绝输入。定义必须对生成代码和包含其头文件的应用编译单元一致。
- 对同一工程分别记录目标链接 map 的代码、只读图片/字库、静态 RAM、router 存储和 LVGL 堆峰值。用目标板测事件到首帧、切页和连续刷新；把显示缓冲、栈、设备数据缓存和图片解码峰值也计入预算。交叉编译的对象段不是完整固件 Flash，PC 模拟器的堆与耗时也不是板上结果。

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
