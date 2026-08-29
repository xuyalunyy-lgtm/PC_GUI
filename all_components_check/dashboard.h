#pragma once
#ifndef UI_EXPORT
#if defined(_WIN32)
#define UI_EXPORT __declspec(dllexport)
#else
#define UI_EXPORT
#endif
#endif
#include <QWidget>
#include <QLabel>
#include <QPushButton>
#include <QSlider>
#include <QPixmap>
#include "comp_meter.h"

class UI_EXPORT Dashboard final : public QWidget {
    Q_OBJECT
public:
    explicit Dashboard(QWidget *parent = nullptr);
signals:
    void actionTriggered();
private:
    QLabel *title_;
    QPushButton *save_button_;
    QSlider *volume_;
    QLabel *hero_image_;
    QWidget *content_panel_;
    QWidget *custom_zone_;
    MeterComponent *meter_view_;
};
