#pragma once
#include "resource_monitor.h"
#include <QDockWidget>

class QMainWindow;
class QLabel;
class QLineEdit;
class QCheckBox;
class QTabBar;
class QTableView;
class QStackedWidget;
class QTextBrowser;
class QToolButton;
class QSortFilterProxyModel;

namespace studio {
class UsageTable;
class ResourcePanel final : public QDockWidget {
    Q_OBJECT
public:
    ResourcePanel(Document &source,QAction *verify,QMainWindow *window);
    QToolButton *statusButton() const {return summary;}
    void setCompiled(quint64 revision,qint64 flash,qint64 staticRam,const QString &message);
signals:
    void locate(const QString &page,const QString &widget);
protected:
    void resizeEvent(QResizeEvent *event) override;
private:
    void markPending();
    void refresh();
    void populate();
    void filter();
    void updateDetails();
    void presentCompiled();
    void activate(const QModelIndex &index);
    Document &doc;
    ResourceMonitor monitor;
    QToolButton *summary;
    QLabel *edition,*flashValue,*ramValue,*peakValue,*measured,*hint;
    QTabBar *tabs;
    QCheckBox *currentOnly;
    QLineEdit *search;
    QStackedWidget *content;
    QTableView *table;
    UsageTable *model;
    QSortFilterProxyModel *sorted;
    QTextBrowser *details;
    quint64 serial=0,revision=0,compiledRevision=0;
    qint64 baselineFlash=0,baselinePeak=0,previousFlash=0,previousPeak=0;
    qint64 measuredFlash=-1,measuredRam=-1;
    QString measurementNote;
    bool dirty=true;
    bool compact=false;
};
}
