#include "appearance.h"

#include <QActionGroup>
#include <QApplication>
#include <QDockWidget>
#include <QHBoxLayout>
#include <QLabel>
#include <QMenu>
#include <QPainter>
#include <QPainterPath>
#include <QSettings>
#include <QStyleHints>
#include <QToolButton>

// Resource initialization must be outside the application namespace when
// studio_ui is linked as a static library.
static bool registerStudioIcons() {
    Q_INIT_RESOURCE(studio_icons);
    return true;
}

namespace studio {
const Theme &theme(bool dark) {
    static const Theme light{"#ffffff", "#f3f6fa", "#d3dce8", "#18273c", "#485b74", "#617289",
                             "#e6efff", "#1757bc", "#edf1f6", "#c1cfe0", "#2563d9", QColor(37, 99, 217, 32),
                             "#2461d4", "#184fb6", "#b33436", "#128271", "#ffffff", "#4e94fa",
                             "#54c7b2", "#3976cf", false};
    static const Theme night{"#1b212c", "#242d3b", "#3b485b", "#edf2fa", "#b8c6d9", "#8d9fb8",
                             "#263e62", "#95c3ff", "#121620", "#303c50", "#80c1ff", QColor(128, 193, 255, 38),
                             "#2860c5", "#2356b6", "#ff9893", "#42c3ac", "#ffffff", "#4e94fa",
                             "#54c7b2", "#72a9ff", true};
    return dark ? night : light;
}

namespace {
QString preference() {
    auto mode = QSettings().value("appearance", "system").toString();
    return mode == "dark" || mode == "light" ? mode : QString("system");
}
} // namespace
bool darkAppearance() {
    static const bool fallback = qApp->palette().window().color().lightness() < 128;
    const auto mode = preference();
    if (mode != "system")
        return mode == "dark";
    const auto scheme = qApp->styleHints()->colorScheme();
    if (scheme != Qt::ColorScheme::Unknown)
        return scheme == Qt::ColorScheme::Dark;
    return fallback;
}

// Small vector marks use the same 20-unit grid at all display scales.
QIcon glyph(Glyph shape) {
    QPixmap img(60, 60);
    img.setDevicePixelRatio(3);
    img.fill(Qt::transparent);
    QPainter p(&img);
    p.setRenderHint(QPainter::Antialiasing);
    const auto &t = theme(darkAppearance());
    const auto color = t.subtle;
    p.setPen(QPen(color, 1.55, Qt::SolidLine, Qt::RoundCap, Qt::RoundJoin));
    switch (shape) {
    case Glyph::Brand:
        p.setPen(Qt::NoPen);
        for (int i = 0; i < 3; ++i) {
            p.setBrush(i == 0 ? t.brandBlue : i == 1 ? t.primary : t.brandGreen);
            p.drawRoundedRect(QRectF(1 + i * 6.5,
                                     i == 1 ? 1
                                     : i    ? 5
                                            : 8,
                                     4.8,
                                     i == 1 ? 18
                                     : i    ? 14
                                            : 11),
                              2, 2);
        }
        break;
    case Glyph::Save:
        p.drawPolygon(QPolygonF{{3, 3}, {14, 3}, {17, 6}, {17, 17}, {3, 17}});
        p.drawRect(QRectF(6, 10, 8, 7));
        p.drawLine(7, 3, 7, 6);
        p.drawLine(7, 6, 12, 6);
        break;
    case Glyph::Undo:
    case Glyph::Redo: {
        if (shape == Glyph::Redo) {
            p.translate(20, 0);
            p.scale(-1, 1);
        }
        p.drawPolyline(QPolygonF{{7, 3}, {3, 7}, {7, 11}});
        QPainterPath path;
        path.moveTo(3, 7);
        path.lineTo(12, 7);
        path.cubicTo(18, 7, 18, 16, 12, 16);
        path.lineTo(9, 16);
        p.drawPath(path);
        break;
    }
    case Glyph::Fit:
        for (int i = 0; i < 4; ++i) {
            p.drawPolyline(QPolygonF{{3, 7}, {3, 3}, {7, 3}});
            p.translate(20, 0);
            p.rotate(90);
        }
        break;
    case Glyph::Play:
        p.setPen(Qt::NoPen);
        p.setBrush(t.onPrimary);
        p.drawPolygon(QPolygonF{{5, 3}, {17, 10}, {5, 17}});
        break;
    case Glyph::Pause:
        p.fillRect(5, 4, 3, 12, t.onPrimary);
        p.fillRect(12, 4, 3, 12, t.onPrimary);
        break;
    case Glyph::Stop:
        p.fillRect(5, 5, 10, 10, t.destructive);
        break;
    case Glyph::Display:
        p.drawRoundedRect(QRectF(2, 3, 16, 11), 2, 2);
        p.drawLine(10, 14, 10, 17);
        p.drawLine(6, 17, 14, 17);
        break;
    case Glyph::Page:
        p.drawPolygon(QPolygonF{{5, 2}, {12, 2}, {16, 6}, {16, 18}, {5, 18}});
        p.drawPolyline(QPolygonF{{12, 2}, {12, 6}, {16, 6}});
        p.drawLine(8, 10, 13, 10);
        p.drawLine(8, 13, 12, 13);
        break;
    case Glyph::Plus:
        p.drawLine(4, 10, 16, 10);
        p.drawLine(10, 4, 10, 16);
        break;
    case Glyph::More:
        p.setPen(Qt::NoPen);
        p.setBrush(color);
        for (int i : {4, 10, 16})
            p.drawEllipse(QPointF(i, 10), 1.4, 1.4);
        break;
    case Glyph::Trash:
        p.drawLine(3, 5, 17, 5);
        p.drawLine(8, 2, 12, 2);
        p.drawPolyline(QPolygonF{{5, 5}, {6, 17}, {14, 17}, {15, 5}});
        p.drawLine(9, 8, 9, 14);
        p.drawLine(11, 8, 11, 14);
        break;
    case Glyph::Export:
        p.drawPolyline(QPolygonF{{3, 12}, {3, 17}, {17, 17}, {17, 12}});
        p.drawLine(10, 2, 10, 12);
        p.drawPolyline(QPolygonF{{6, 8}, {10, 12}, {14, 8}});
        break;
    case Glyph::Settings:
        for (int y : {5, 10, 15}) {
            const int x = y == 10 ? 13 : 7;
            p.drawLine(3, y, x - 2, y);
            p.drawEllipse(QPointF(x, y), 1.8, 1.8);
            p.drawLine(x + 2, y, 17, y);
        }
        break;
    case Glyph::Float:
        p.drawPolyline(QPolygonF{{8, 4}, {3, 4}, {3, 17}, {16, 17}, {16, 12}});
        p.drawLine(9, 11, 17, 3);
        p.drawPolyline(QPolygonF{{11, 3}, {17, 3}, {17, 9}});
        break;
    case Glyph::Dock:
        p.drawRect(QRectF(3, 4, 14, 12));
        p.drawLine(8, 4, 8, 16);
        break;
    case Glyph::Close:
        p.drawLine(5, 5, 15, 15);
        p.drawLine(5, 15, 15, 5);
        break;
    case Glyph::Expanded:
    case Glyph::Collapsed:
        p.setPen(Qt::NoPen);
        p.setBrush(t.subtle);
        if (shape == Glyph::Expanded)
            p.drawPolygon(QPolygonF{{3, 6}, {17, 6}, {10, 15}});
        else
            p.drawPolygon(QPolygonF{{6, 3}, {15, 10}, {6, 17}});
        break;
    case Glyph::Favorite:
    case Glyph::Unpinned:
        if (shape == Glyph::Favorite) {
            p.setPen(Qt::NoPen);
            p.setBrush(t.accent);
        }
        p.drawPolygon(QPolygonF{{10, 1},
                                {12.8, 6.7},
                                {19, 7.6},
                                {14.5, 12},
                                {15.6, 18},
                                {10, 15.2},
                                {4.4, 18},
                                {5.5, 12},
                                {1, 7.6},
                                {7.2, 6.7}});
        break;
    case Glyph::Data:
        p.drawLine(4, 16, 4, 10);
        p.drawLine(10, 16, 10, 3);
        p.drawLine(16, 16, 16, 6);
        break;
    case Glyph::Overflow:
        // The tool bar's own overflow button is only 12 pixels wide.
        p.setPen(QPen(color, 2, Qt::SolidLine, Qt::RoundCap, Qt::RoundJoin));
        p.drawPolyline(QPolygonF{{5, 5}, {9, 10}, {5, 15}});
        p.drawPolyline(QPolygonF{{11, 5}, {15, 10}, {11, 15}});
        break;
    }
    p.end();
    return QIcon(img);
}

void installDockTitle(QDockWidget *dock) {
    auto strip = new QWidget(dock);
    strip->setObjectName("dockTitle");
    strip->setAttribute(Qt::WA_StyledBackground);
    strip->setFixedHeight(32);
    auto layout = new QHBoxLayout(strip);
    layout->setContentsMargins(10, 2, 5, 2);
    layout->setSpacing(2);
    auto title = new QLabel(dock->windowTitle());
    title->setAttribute(Qt::WA_TransparentForMouseEvents);
    title->setTextFormat(Qt::PlainText);
    title->setSizePolicy(QSizePolicy::Ignored, QSizePolicy::Preferred);
    layout->addWidget(title, 1);
    QObject::connect(dock, &QWidget::windowTitleChanged, title, &QLabel::setText);
    auto button = [&](const QString &id) {
        auto tool = new QToolButton;
        tool->setObjectName(id);
        tool->setProperty("compact", true);
        tool->setFixedSize(24, 24);
        tool->setIconSize({16, 16});
        tool->setDefaultAction(new QAction(tool));
        layout->addWidget(tool);
        return tool;
    };
    auto floating = button("dockFloat"), close = button("dockClose");
    auto refresh = [=] {
        auto set = [](QToolButton *tool, Glyph icon, const QString &label) {
            auto a = tool->defaultAction();
            a->setText(label);
            a->setIcon(glyph(icon));
            a->setProperty("glyph", int(icon));
            tool->setAccessibleName(label);
        };
        set(floating, dock->isFloating() ? Glyph::Dock : Glyph::Float, dock->isFloating() ? "停靠" : "浮动");
        set(close, Glyph::Close, "关闭");
        floating->setVisible(dock->features().testFlag(QDockWidget::DockWidgetFloatable));
        close->setVisible(dock->features().testFlag(QDockWidget::DockWidgetClosable));
    };
    QObject::connect(floating, &QToolButton::clicked, dock,
                     [dock] { dock->setFloating(!dock->isFloating()); });
    QObject::connect(close, &QToolButton::clicked, dock, &QWidget::close);
    QObject::connect(dock, &QDockWidget::topLevelChanged, strip, refresh);
    QObject::connect(dock, &QDockWidget::featuresChanged, strip, refresh);
    dock->setTitleBarWidget(strip);
    refresh();
}

void applyAppearance(QWidget *window) {
    [[maybe_unused]] static const bool loaded = registerStudioIcons();
    const bool dark = darkAppearance();
    const auto &colors = theme(dark);
    const auto panel = colors.panel, field = colors.field, edge = colors.edge, text = colors.text,
               subtle = colors.subtle, muted = colors.muted, selected = colors.selected,
               accent = colors.accent;
    QPalette palette = qApp->palette();
    palette.setColor(QPalette::Window, panel);
    palette.setColor(QPalette::Base, panel);
    palette.setColor(QPalette::AlternateBase, field);
    palette.setColor(QPalette::Button, field);
    palette.setColor(QPalette::Highlight, selected);
    palette.setColor(QPalette::HighlightedText, accent);
    palette.setColor(QPalette::Light, panel);
    palette.setColor(QPalette::Mid, edge);
    palette.setColor(QPalette::Dark, muted);
    palette.setColor(QPalette::PlaceholderText, muted);
    for (auto role : {QPalette::Text, QPalette::WindowText, QPalette::ButtonText}) {
        palette.setColor(role, text);
        palette.setColor(QPalette::Disabled, role, muted);
    }
    // Fusion draws native spin buttons, check marks, menus and the
    // non-editable combo box with the application palette.
    if (qApp->palette() != palette)
        qApp->setPalette(palette);
    window->setPalette(palette);
    window->setProperty("isDark", dark);
    QString css = R"(
        QWidget {font-family:"Microsoft YaHei UI","Microsoft YaHei","Noto Sans CJK SC","Segoe UI","Arial";font-size:13px;color:$text}
        QMainWindow,QDockWidget,QDialog,QMenu,QMenuBar,QToolBar,QStatusBar,
        QWidget#firmwareSimulator,QWidget#propertyPane,QAbstractItemView {background:$panel}
        QMainWindow::separator,QSplitter::handle {background:$edge;width:1px;height:1px}
        QMainWindow::separator:hover,QSplitter::handle:hover {background:$accent}
        QWidget#dockTitle {background:$panel;border-bottom:1px solid $edge}
        QWidget#dockTitle QLabel {color:$text;font-weight:bold;padding:0}
        QMenuBar {padding:2px 6px}
        QMenuBar::item {padding:4px 9px}
        QMenu {border:1px solid $edge;padding:4px}
        QMenu::item {padding:6px 24px;border-radius:4px}
        QMenu::separator {height:1px;background:$edge;margin:4px 6px}
        QMenu::item:selected,QMenuBar::item:selected {background:$selected;color:$accent}
        QToolBar {padding:6px 12px;spacing:4px;border:0;border-bottom:1px solid $edge}
        QToolBar::separator {width:1px;background:$edge;margin:5px 6px}
        QToolButton#qt_toolbar_ext_button {padding:0}
        QToolTip {background:$field;color:$text;border:1px solid $edge;padding:2px}
        QStatusBar {border-top:1px solid $edge;padding:3px 9px}
        QStatusBar::item {border:0}
        QToolButton#resourceStatus {color:$accent;font-weight:normal;font-size:12px;padding:5px 9px}
        QToolButton#resourceStatus:checked,QToolButton#resourceStatus:hover {background:$selected}
        QWidget#usageSummary {background:$field;border-radius:6px}
        QLabel[metric=true] {font-weight:bold}
        QLabel#estimatedFlash {color:$accent}
        QToolButton#resourceCompile {color:$accent;background:$selected;padding:5px 8px}
        QTableView#resourceTable {font-size:12px;background:$panel}
        QTableView#resourceTable::item:hover {background:$field}
        QTextBrowser#usageDetails {background:$panel;font-size:12px}
        QStatusBar QLabel,QLabel#simStatus,QLabel[muted=true] {color:$subtle;font-size:12px;padding:1px 6px}
        QTabWidget::pane {border:0}
        QTabBar::tab {padding:7px 10px;color:$subtle;border-bottom:2px solid $edge}
        QTabBar::tab:selected {color:$accent;border-bottom-color:$accent;font-weight:bold}
        QTabBar::tab:hover {background:$field}
        QAbstractItemView,QHeaderView::section,QTableCornerButton::section {border:0;outline:0;selection-color:$accent;selection-background-color:$selected}
        QHeaderView::section {background:$field;padding:5px;color:$subtle;font-size:12px;border-bottom:1px solid $edge}
        QListWidget::item {padding:6px 7px;border-radius:6px}
        QListWidget::item:hover,QTreeWidget::item:hover {background:$field}
        QListWidget::item:selected,QTreeWidget::item:selected {background:$selected;color:$accent}
        QLineEdit,QPlainTextEdit,QComboBox,QSpinBox {
            background:$field;border:1px solid $edge;border-radius:6px;padding:4px 6px;min-height:20px
        }
        QComboBox,QSpinBox {padding-right:20px}
        QComboBox::drop-down,QSpinBox::up-button,QSpinBox::down-button {
            subcontrol-origin:border;border:0;background:transparent;width:20px;margin-right:2px
        }
        QComboBox::drop-down {subcontrol-position:top right}
        QSpinBox::up-button {subcontrol-position:top right;padding-top:3px}
        QSpinBox::down-button {subcontrol-position:bottom right;padding-bottom:3px}
        QComboBox::down-arrow,QSpinBox::down-arrow {image:url(:/down.xpm);width:9px;height:5px}
        QSpinBox::up-arrow {image:url(:/up.xpm);width:9px;height:5px}
        QSpinBox QLineEdit,QComboBox QLineEdit {background:transparent;border:0;padding:0;min-height:0}
        QLineEdit[invalid=true] {border-color:$destructive}
        QLabel#settingsError {color:$destructive}
        QCheckBox::indicator,QAbstractItemView::indicator {
            width:14px;height:14px;border-radius:4px;background:$field;border:1px solid $muted
        }
        QCheckBox::indicator:checked,QAbstractItemView::indicator:checked {
            background:$primary;border-color:$primary;image:url(:/check.xpm)
        }
        QCheckBox::indicator:checked:disabled {background:$muted;border-color:$muted}
        QCheckBox::indicator:hover {border-color:$accent}
        QLineEdit:hover,QSpinBox:hover,QComboBox:hover,QPlainTextEdit:hover {border-color:$muted}
        QLineEdit:focus,QSpinBox:focus,QComboBox:focus,QPlainTextEdit:focus {border-color:$accent}
        QPushButton,QToolButton {background:$field;border:0;border-radius:6px;padding:6px 11px}
        QToolButton {background:transparent;padding:7px;border-radius:4px}
        QToolButton[compact=true]{padding:3px}
        QToolButton::menu-indicator {image:none}
        QToolButton:hover,QPushButton:hover,QToolButton:checked,QPushButton:checked {background:$selected;color:$accent}
        QToolButton:pressed,QPushButton:pressed {background:$edge}
        QDialogButtonBox QPushButton {min-width:48px}
        QDialogButtonBox QPushButton:default {background:$primary;color:$onPrimary}
        QDialogButtonBox QPushButton:default:hover,QDialogButtonBox QPushButton:default:pressed {background:$primaryHover}
        QToolButton#run {background:$primary;color:$onPrimary;padding:7px 13px;font-weight:bold;border-radius:6px}
        QToolButton#run:hover,QToolButton#run:pressed {background:$primaryHover}
        QToolButton#openSimulator,QToolButton#exportMenu {padding:7px 10px;border:1px solid $edge}
        QToolButton[favorite=true] {background:transparent;color:$muted;padding:3px}
        QToolButton[favorite=true]:checked {color:$accent}
        QPushButton[section=true] {background:$field;color:$text;font-weight:bold;text-align:left;padding:5px 8px}
        QWidget[coordinate=true] QLabel {color:$subtle;font-size:12px;font-weight:bold}
        QWidget[coordinate=true] QSpinBox {padding-left:4px}
        QScrollArea {border:0;background:$panel}
        QScrollBar:vertical {background:transparent;width:8px;margin:0}
        QScrollBar:horizontal {background:transparent;height:8px;margin:0}
        QScrollBar::handle {background:$edge;border-radius:4px;min-height:22px;min-width:22px}
        QScrollBar::handle:hover {background:$muted}
        QScrollBar::add-line,QScrollBar::sub-line {width:0;height:0;border:0}
        QScrollBar::add-page,QScrollBar::sub-page {background:transparent}
        QLabel[monitor=true] {padding:2px 0 13px 0}
        QLabel[caption=true] {color:$subtle;font-size:12px}
        QLabel#documentName,QLabel#pageTitle,QLabel#brand {font-weight:bold;font-size:14px}
        QLabel#brand {font-size:15px;padding-right:5px}
        QLabel#activePage {color:$subtle;padding:0 6px}
        QProgressBar {background:$field;border:0;border-radius:4px}
        QProgressBar::chunk {background:$flashBar;border-radius:4px}
        QWidget:disabled {color:$muted}
    )";
    css.replace("$panel", panel.name())
        .replace("$field", field.name())
        .replace("$edge", edge.name())
        .replace("$text", text.name())
        .replace("$subtle", subtle.name())
        .replace("$selected", selected.name())
        .replace("$muted", muted.name())
        .replace("$accent", accent.name())
        .replace("$primaryHover", colors.primaryHover.name())
        .replace("$primary", colors.primary.name())
        .replace("$onPrimary", colors.onPrimary.name())
        .replace("$flashBar", colors.flashBar.name())
        .replace("$destructive", colors.destructive.name());
    window->setStyleSheet(css);
}

void spaceDialog(QLayout *layout) {
    layout->setContentsMargins(18, 16, 18, 16);
    layout->setSpacing(12);
}

void addAppearanceMenu(QMenu *view, QWidget *window) {
    auto menu = view->addMenu("外观");
    auto group = new QActionGroup(menu);
    for (const auto &[mode, name] :
         QList<QPair<QString, QString>>{{"system", "跟随系统"}, {"light", "浅色"}, {"dark", "深色"}}) {
        auto action = menu->addAction(name);
        action->setObjectName("appearance_" + mode);
        action->setCheckable(true);
        action->setData(mode);
        group->addAction(action);
        action->setChecked(mode == preference());
    }
    auto refresh = [window] {
        applyAppearance(window);
        for (auto child : window->findChildren<QWidget *>("firmwareSimulator"))
            applyAppearance(child);
        for (auto action : window->findChildren<QAction *>()) {
            const auto icon = action->property("glyph");
            if (icon.isValid())
                action->setIcon(glyph(Glyph(icon.toInt())));
        }
        for (auto button : window->findChildren<QAbstractButton *>()) {
            const auto icon = button->property("glyph");
            if (icon.isValid())
                button->setIcon(glyph(Glyph(icon.toInt())));
        }
    };
    QObject::connect(group, &QActionGroup::triggered, view, [refresh](QAction *action) {
        QSettings().setValue("appearance", action->data());
        refresh();
    });
    QObject::connect(qApp->styleHints(), &QStyleHints::colorSchemeChanged, view, [refresh] {
        if (preference() == "system")
            refresh();
    });
}
} // namespace studio
