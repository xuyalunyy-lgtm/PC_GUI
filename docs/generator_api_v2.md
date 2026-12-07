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

## 接入板级构建

Generator API v2、v3、v4 都生成 `ui_generated` 静态库。在已有 `lvgl::lvgl` 目标的板级 CMake 工程中，假设导出目录为 `ui/`：

```cmake
add_subdirectory(ui)
target_link_libraries(firmware PRIVATE ui_generated)
```

使用 Keil、IAR 或自有 Makefile 时，读取导出目录的 `ui_manifest.json`：把 `build.sources` 列出的 C 文件加入编译，把 `build.include_dirs` 加入头文件搜索路径，从 `build.entry_header`（`ui_generated.h`）接入。所有路径都相对清单所在目录。板端还需提供清单指定版本的 LVGL，并启用 `required_lvgl_config` 中的配置。

`generated_files` 是交付文件清单，还包括预览、测试、原始图片和报告；请勿把整个目录的 `*.c` 递归加入固件。旧导出包没有 `build` 字段，可继续使用其中的 `CMakeLists.txt`，或重新导出以获得构建清单。

重复导出时，`user/` 下已有的 hooks、设备数据端口和兼容适配器保留原内容。每个 `.h` 和 `.c` 独立处理：缺少哪一个，就补哪一个。内容未变的页面源码保留修改时间，增量构建可复用对应的目标文件。

## 实例与内存

多实例：每个显示栈持有独立 hooks 和 router；每个 router 同时只保留一个活动页面的 LVGL 对象树。若需要应用预分配路由上下文，使用 `ui_router_storage_size()`、`ui_router_storage_alignment()` 和 `ui_router_init_in_place()`，结束后调用 `ui_router_deinit()`。这只预分配上下文；LVGL 对象和回页快照仍使用 LVGL 堆。

## 嵌入式资源预算

- v2 的共用样式、Grid 描述和回页字段描述放入只读数据。离开非空页面时才分配快照，按实际文本字节打包；同页复用已有容量，只在需要增长时先分配新块、再释放旧块。快照分配失败时切页或 `Back` 返回 `false`，活动页和历史保持不变。销毁或反初始化路由时释放所有快照。
- `UI_PAGE_RUNTIME_TEXT_CAPACITY` 是每个回页文本的上限，默认 256 字节（含 NUL），超限按 UTF-8 字符边界截断；公开的 `ui_page_*_runtime_state_t` 仍按该容量为每个文本分配固定缓冲。`UI_CONTROL_TEXT_CAPACITY` 是外部文本或选项的缓存容量，默认也是 256 字节，超限拒绝输入。两个宏的定义必须对生成代码和使用其头文件的应用编译单元一致。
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

Qt 和仅指定 `lvgl_version: "8"` 的旧草稿默认使用 v1；显式选择 `lvgl_release: "8.4.0"` 的板端工程使用 v2。
