#include "dashboard.h"

Dashboard::Dashboard(QWidget *parent) : QWidget(parent) {
/* --- GUI GENERATED CODE BEGIN: DO NOT TOUCH --- */
    title_ = new QLabel(this);
    title_->setObjectName("title");
    title_->setProperty("text", QStringLiteral("Dashboard"));
    title_->setGeometry(16, 12, 240, 28);
    save_button_ = new QPushButton(this);
    save_button_->setObjectName("save_button");
    save_button_->setProperty("text", QStringLiteral("Save"));
    save_button_->setGeometry(16, 52, 120, 36);
    volume_ = new QSlider(this);
    volume_->setObjectName("volume");
    volume_->setGeometry(16, 98, 180, 24);
    hero_image_ = new QLabel(this);
    hero_image_->setObjectName("hero_image");
    hero_image_->setPixmap(QPixmap(":/images/hero.png"));
    hero_image_->setGeometry(216, 52, 88, 70);
    content_panel_ = new QWidget(this);
    content_panel_->setObjectName("content_panel");
    content_panel_->setGeometry(16, 132, 288, 38);
    custom_zone_ = new QWidget(this);
    custom_zone_->setObjectName("custom_zone");
    custom_zone_->setGeometry(16, 184, 130, 40);
    /* === USER CUSTOM CODE VIA AGENT BEGIN === */
    /* === USER CUSTOM CODE VIA AGENT END === */
    meter_view_ = new MeterComponent(this, 130, 40);
    meter_view_->setObjectName("meter_view");
    meter_view_->setGeometry(166, 184, 130, 40);
/* --- GUI GENERATED CODE END --- */
}
