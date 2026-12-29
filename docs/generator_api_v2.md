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
3. 每个实例保留一份独立的回调表。在路由销毁前，表的地址必须保持有效。以下代码适用于当前作用域覆盖路由整个生命周期的情况。

```c
ui_project_hooks_t hooks = {0};
ui_user_hooks_configure(&hooks);
ui_router_t *router = ui_router_create(parent, &hooks, user_data);
```

4. 用枚举更新绑定字段：`ui_page_main_set_text(page, UI_PAGE_MAIN_TEXT_TITLE, "Hi");`
5. 销毁：`ui_router_destroy(router);`

STM32CubeIDE 示例把回调表保存在 `ui_board_app_t` 中，`ui_board_start` 会配置并绑定回调。ESP-IDF 示例的 `ui_esp_start` 接收调用方持有的表。直接调用底层 `ui_router_create` 时，若无需绑定业务回调，可明确把第二个参数设为 `NULL`。

## 接入板级构建

采用独立目录导出再手动复制时，请参阅[固件复制与更新](firmware_delivery.md)。以下说明适用于完整导出目录。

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
- v2 路由快照按实际 UTF-8 字节数保存文字。v3/v4 的 `UI_PAGE_RUNTIME_TEXT_CAPACITY` 是各文本字段的内联容量（含 NUL）。较长的文字由每页一块按需分配的 LVGL 堆内存完整保存，切页时若无法分配，导航返回 `false`，保留当前页和历史记录。外部文本或选项仍受 `UI_CONTROL_TEXT_CAPACITY` 限制。两个容量均默认取工程的 `control_text_capacity`（未设置时用数据契约的 `string_capacity`，再缺省为 256 字节），修改后应统一重新编译。
- v3/v4 路由自动管理快照。手写代码调用原有的 `ui_page_*_capture_runtime_state` 时需要检查布尔返回值。该函数只写入内联缓冲，超出容量时返回 `false` 并清除 `captured`，避免恢复半段文字。
- 手动保存长文本时，将快照初始化为 `{0}`，调用 `ui_page_*_capture_owned_runtime_state`，用完调用 `ui_page_*_release_runtime_state`。成功捕获的长文本可完整恢复，分配失败时保留上次快照。持有堆内存的快照禁止浅复制，也不要在释放前改用内联捕获函数。重新生成后请一起更新头文件和 C 文件。
- 回页快照（v2 的路由快照，v3/v4 的 `ui_page_*_runtime_state_t`）只保存创建后可能改变的内容：可交互控件的值与选中状态、有文本绑定或“外部控制”的文字、被“设置文字”事件改写的控件、文本框输入和圆弧数值标签。其余文字由页面创建函数原样重建，不占快照内存。
  - 固件若在 hooks 里通过 `page->...` 直接改写这些“静态”文字或可见性，离开页面再返回后不会恢复；需要保留的改动请改用生成的 setter（勾选“外部控制”），或在页面的 `on_enter` hook 里重新设置。
- 生成代码对字面量文字使用 `lv_label_set_text_static`，文字直接指向只读数据。不要在固件里把这些标签设为 LVGL 8.4 的 `LV_LABEL_LONG_DOT`：该模式会改写文字缓冲区来写省略号，指向 Flash 时会触发硬件异常（LVGL 9.5 只会少显示省略号）。确需截断显示时，先用 `lv_label_set_text` 设置一份可写副本。
- 生成的 C 字符串把非 ASCII 字符写成 UTF-8 字节转义（`\xE4\xB8\xAD`），不依赖编译器源码或执行字符集，MSVC、IAR、Keil 下结果一致。字体里没有的字符（例如表情符号）不会进入字库子集，设备上显示为 LVGL 的占位方框（`LV_USE_FONT_PLACEHOLDER`）或空白；编辑器问题面板会以 `font.glyph_not_in_font` 警告列出这些字符和首个使用它们的控件。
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
