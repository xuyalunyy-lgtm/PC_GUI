# 手动接入和更新固件

在桌面编辑器里选择独立的完整导出目录，例如 `out/`。LVGL 生成器 API v2 至 v4 还会在旁边生成 `out-delivery/`。两者都应放在固件工程的自动扫描范围之外。以下步骤只需要复制包，完整导出保留原布局、示例和诊断报告。

```text
out/                       完整导出，含 ui_manifest.json
out-delivery/
  firmware/                UI 源码、头文件、转换后的图片和字体
  user_template/           新业务文件的空白模板
  board/                   与目标板对应的构建文件或启动代码
  更新清单.md              本次构建输入和相对上次成功交付的差异
  .agent-gui/              工具维护的归属和比较记录，无需复制
```

## 首次接入

1. 在固件中指定一个 UI 根目录。把 `firmware/` **里面的内容**复制到该目录，保留子目录结构。
2. 将 `user_template/` 内的文件补到 UI 根目录的 `user/`。逐个检查同名文件，已有实现留在原处。
3. 将 `board/` 内的内容放到 UI 根目录。已有自定义构建规则时按清单合并。
4. 从 `ui_generated.h` 接入，按 `更新清单.md` 配置目标 LVGL 版本、必需宏和头文件路径，编译链接并在设备上验证。

| 目标板 | UI 根目录及构建入口 |
| --- | --- |
| 通用 CMake | 在定义了 `lvgl::lvgl` 的工程中用 `add_subdirectory` 引入 UI 根目录，链接 `ui_generated` |
| ESP-IDF | 把 UI 根目录放进 `components/`，使用复制包中的组件版 `CMakeLists.txt` 和 `idf_component.yml` |
| PlatformIO | 把 UI 根目录放进 `lib/`，使用 `library.json` 的文件过滤规则 |
| STM32CubeIDE | 按清单加入源文件和头文件目录，另外的启动代码位于 `stm32cubeide/ui_board_glue.c`，已计入清单 |

每个源文件只加入一次。请勿把整个复制包加入自动扫描，也不要把 `user_template/` 和已接入的 `user/` 一起编译。

## 后续更新

在相同路径导出。更新 `firmware/` 对应的文件，核对板级改动。业务模板只补缺失文件，接口改动手动合入已有实现。比如 LVGL 9.5 从 API v2 升至 v3 时，除了新增 `data/`，还需按清单补齐 `user/ui_device_data_port.{c,h}` 和 `user/ui_data_port_v2_compat.{c,h}`，并核对回调签名。

差异只比较两次成功生成的复制包。编辑器并不知道哪一版已实际进入固件。首次接入或跳过中间版本时，以**本版完整构建清单**为准。对“建议移出构建”的项目，先在固件中核实用途，保留有用的手写实现。编辑器只管理导出和复制包，不会替你修改实际固件工程。

如果完整导出已成功而复制包更新失败，先暂停复制。关闭占用文件的程序，核对是否放入了手写文件或其他工程。请备份改动并另选空目录重新生成，或解决冲突后在原路径再次生成。发布中断时下次更新会尝试恢复，工具不会强制覆盖外部修改。请勿手工修改归属记录。

## 预检与命令行

- 对话框里的“用默认宏预检”在临时目录检查设计，使用 `LV_CONF_SKIP` 和工程要求的宏，不产生复制包。
- 勾选导出预检或执行 `python ui_productivity.py generate panel.json -o out --compile-check` 时，优先使用 `out/lv_conf.h`，缺少时沿用默认宏。成功后 `out/ui_manifest.json` 的 `compile_scope` 记录 SDK、检查类型和配置来源。
- 预检运行 clang C99 语法检查，不执行固件编译链接和设备运行。失败时原有完整导出与复制包保持不变。缺少 SDK 时可取消勾选继续生成，源码环境可用 `python -m scripts.runtime.prepare_runtime --profile full` 准备依赖。
- CLI `generate` 将复制目录或更新失败警告写到标准错误流。完整导出成功时退出码仍为 0。CLI `tune` 按原事务更新工程与完整导出，需要复制包时再执行 `generate`。旧版 API v1 和 Qt 沿用原有导出方式。
