#pragma once
#include <QWidget>

class Dashboard final : public QWidget {
    Q_OBJECT
public:
    explicit Dashboard(QWidget *parent = nullptr);
signals:
    void actionTriggered();
private:
    QLabel *title_;
    QPushButton *save_button_;
};
