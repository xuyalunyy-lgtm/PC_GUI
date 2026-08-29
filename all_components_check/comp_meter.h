#pragma once
#ifndef UI_EXPORT
#if defined(_WIN32)
#define UI_EXPORT __declspec(dllexport)
#else
#define UI_EXPORT
#endif
#endif
#include <QWidget>

class UI_EXPORT MeterComponent final : public QWidget {
    Q_OBJECT
public:
    explicit MeterComponent(QWidget *parent = nullptr, int w = 130, int h = 40);
};
