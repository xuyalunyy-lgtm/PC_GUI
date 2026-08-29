#include "dashboard.h"

Dashboard::Dashboard(QWidget *parent) : QWidget(parent) {
/* --- GUI GENERATED CODE BEGIN: DO NOT TOUCH --- */
    title_ = new QLabel(this);
    title_->setObjectName("title");
    title_->setProperty("text", QStringLiteral("Dashboard"));
    title_->setGeometry(24, 20, 240, 36);
    save_button_ = new QPushButton(this);
    save_button_->setObjectName("save_button");
    save_button_->setProperty("text", QStringLiteral("Save"));
    save_button_->setGeometry(24, 80, 180, 40);
/* --- GUI GENERATED CODE END --- */
}
