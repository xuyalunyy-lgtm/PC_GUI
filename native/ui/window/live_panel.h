#pragma once
#include <QJsonObject>
#include <QTimer>

class QAbstractButton;
class QComboBox;
class QDockWidget;
class QHBoxLayout;
class QLabel;
class QMainWindow;
class QProgressBar;
class QPushButton;
class QSpinBox;
class QTableWidget;
class QWidget;

namespace studio {
class Document;
class Preview;

// The live-data dock and the run-mode inspector present the same simulated device.
class LivePanel final : public QObject {
    Q_OBJECT
public:
    LivePanel(Document &document, bool &refreshing) : doc(document), updating(refreshing) {}
    QWidget *setupMonitor();
    QDockWidget *setup(QMainWindow *host);
    void loadSamples();
    void refreshSamples();
    void displaySample();
    void showDataValues();
    void updateMonitor();
    void updateProgress(const Preview &preview);
    void resetRequests();
    void confirmRequest();
    void refreshMode();

signals:
    void status(const QString &text);
    void simulation();
    void sampleDisplayed(const QString &tip);

private:
    void addDataTable(QHBoxLayout *content);
    void addSamples(QHBoxLayout *content);
    void applySample(int row);

    Document &doc;
    bool &updating;
    QDockWidget *live;
    QLabel *sessionPage, *sessionValue, *sessionRequest, *confirmation, *valueCaption, *requestCaption;
    QPushButton *editSample;
    QProgressBar *videoProgress;
    QComboBox *manualAlarm, *manualDoor;
    QSpinBox *manualTemp, *interval;
    QTableWidget *dataValues = nullptr, *samples;
    QJsonObject loadedSimulation;
    QTimer cycle;
    QAbstractButton *play;
    QStringList confirmations;
    int sampleIndex = -1, remaining = -1;
};
} // namespace studio
