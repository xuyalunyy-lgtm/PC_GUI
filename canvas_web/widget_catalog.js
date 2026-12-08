/* Widget names, categories, purpose search and icons used throughout the workbench. */
(function (global) {
  "use strict";

  const CONTAINER_TYPES = new Set(["container", "custom_container", "list", "table", "tabview", "tileview"]);
  const WIDGET_TYPE_LABELS = {
    spinbox: "逐位数值框", line: "矢量折线", spangroup: "富文本",
    label: "文本", button: "按钮", slider: "滑块", image: "图片", container: "容器",
    custom_container: "自定义容器", component: "组件", switch: "开关", checkbox: "复选框",
    bar: "进度条", arc: "圆弧", dropdown: "下拉框", roller: "滚轮", textarea: "文本输入",
    keyboard: "键盘", list: "列表", table: "表格", tabview: "标签页", tileview: "平铺视图",
    chart: "图表", scale: "刻度", meter: "仪表", spinner: "旋转等待", led: "指示灯", video: "视频（MP4）",
  };
  const WIDGET_ICONS = {
    spinbox: "dial", line: "chart", spangroup: "text",
    label: "text", textarea: "input", keyboard: "keyboard",
    button: "button", checkbox: "check", switch: "switch", dropdown: "dropdown", roller: "roller",
    bar: "range", slider: "slider", arc: "dial", scale: "ruler", meter: "dial", chart: "chart",
    led: "light", spinner: "spin", image: "media", video: "play", component: "pages",
    container: "frame", list: "list", table: "table", tabview: "pages", tileview: "widget",
  };
  const WIDGET_CATEGORIES = {
    spinbox: "input", line: "basic", spangroup: "basic",
    label: "basic", button: "basic",
    slider: "input", switch: "input", checkbox: "input", dropdown: "input", roller: "input", textarea: "input", keyboard: "input",
    image: "media", video: "media",
    bar: "data", arc: "data", scale: "data", meter: "data", chart: "data", led: "data", spinner: "data",
    container: "layout", custom_container: "layout", list: "layout", table: "layout", tabview: "layout", tileview: "layout", component: "layout",
  };
  function widgetCategory(typeOrWidget) {
    if (typeOrWidget && typeof typeOrWidget === "object") {
      return WIDGET_CATEGORIES[typeOrWidget.native_mp4 ? "video" : typeOrWidget.type] || "basic";
    }
    return WIDGET_CATEGORIES[typeOrWidget] || "basic";
  }

  function workbenchIcon(name) {
    const ns = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(ns, "svg");
    const use = document.createElementNS(ns, "use");
    svg.setAttribute("class", "ui-icon");
    svg.setAttribute("aria-hidden", "true");
    use.setAttribute("href", "#icon-" + name);
    svg.append(use);
    return svg;
  }
  const WIDGET_USES = {
    spinbox: "用旋钮编码器逐位微调工业参数，支持定点小数。",
    line: "用坐标点绘制矢量分割线或折线。",
    spangroup: "在同一段落组合不同字号、颜色的数值与单位。",
    label: "显示标题、单位或一行说明文字。",
    button: "响应点击；可以设置按钮按下变色，或用点击事件跳转页面。",
    container: "把子控件放在一起，用 Flex / Grid 自动排列。",
    custom_container: "为一组子控件建立可单独设置外观和布局的区域。",
    image: "显示图标、照片或 GIF；可选择资源和适配方式。",
    video: "选择本地 MP4 原片，每页一个；Windows 原生验证播放，设备端需自接解码器。",
    slider: "拖动调节亮度、音量等连续数值。",
    switch: "切换开关，例如启用或停用某项设置。",
    checkbox: "勾选或取消一个选项，适合多选设置。",
    dropdown: "从下拉列表中选择一项，节省屏幕空间。",
    roller: "用滚轮上下滚动选择档位或选项。",
    textarea: "输入或修改文字，可连接屏幕键盘。",
    keyboard: "用屏幕软键盘向文本输入框录入文字。",
    bar: "用进度条显示电量或任务完成比例；在 LVGL 9 工程中可绑定数据点显示传感器数值。",
    arc: "用圆弧显示或调节数值，适合环形仪表。",
    list: "把菜单项放在可滚动的列表中。",
    table: "编辑行列数据；每行一条记录，用 | 分列，也可从电子表格粘贴。",
    tabview: "用标签页组织不同内容区域。",
    tileview: "用可滑动的平铺页组织相邻视图。",
    chart: "输入采样点绘制趋势曲线，预览和设备共用相同序列。",
    scale: "在仪表上显示刻度尺，使用 LVGL 9 的 Scale 控件。",
    meter: "显示仪表刻度；LVGL 8 使用 Meter，LVGL 9 使用 Scale。",
    spinner: "显示旋转等待动画，适合没有确定进度的加载过程。",
    led: "用指示灯表示设备状态。",
    component: "插入已有公共组件的实例，复用同一套界面。",
  };

  function widgetTypeLabel(widget) {
    if (widget?.native_mp4) return "视频（MP4）";
    return WIDGET_TYPE_LABELS[widget?.type] || widget?.type || "";
  }

  global.EditorWidgetCatalog = { CONTAINER_TYPES, WIDGET_TYPE_LABELS, WIDGET_ICONS, WIDGET_USES, widgetCategory, widgetTypeLabel, workbenchIcon };
})(window);
