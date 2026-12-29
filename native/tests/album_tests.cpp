#include "media.h"
#include "window.h"
#include <QApplication>
#include <QFile>
#include <QFileDialog>
#include <QDir>
#include <QMessageBox>
#include <QSettings>
#include <QSignalSpy>
#include <QTemporaryDir>
#include <QTest>
#include <QEventLoop>
#include <QElapsedTimer>
#include <algorithm>

using namespace studio;
class AlbumTests : public QObject {
    Q_OBJECT
    QTemporaryDir home;
    QSet<QString> visited;
    int animated=0,stills=0,videos=0;
    QString output;

    void press(Window &window,const QJsonObject &w,const QString &destination,int depth){
        auto &doc=window.doc;
        QVERIFY(!destination.isEmpty());
        QTRY_VERIFY_WITH_TIMEOUT(window.preview.ready(),8000);
        auto canvas=window.findChild<Canvas*>("designCanvas");
        QVERIFY(canvas);
        const QPoint point(w["x"].toInt()+w["w"].toInt()/2,w["y"].toInt()+w["h"].toInt()/2);
        QTest::mouseClick(canvas,Qt::LeftButton,Qt::NoModifier,canvas->fromDevice(point));
        QTRY_COMPARE_WITH_TIMEOUT(doc.pageId(),destination,4000);
        QCOMPARE(doc.stackDepth(),depth);
    }

    void visit(Window &window,int depth){
        auto &doc=window.doc;
        const auto id=doc.pageId();
        QVERIFY(!visited.contains(id));visited.insert(id);
        QVERIFY(depth<=4);
        QTRY_VERIFY_WITH_TIMEOUT(window.preview.ready(),8000);
        QTRY_COMPARE(window.preview.frameContext()["page"].toString(),id);
        const auto image=window.preview.image();
        if(!output.isEmpty()){
            QVERIFY(image.save(output+"/"+id+".png"));
            if(id=="home")QVERIFY(window.grab().save(output+"/workspace.png"));
        }
        QList<QJsonObject> actions;
        int back=0;
        for(auto value:doc.widgets()){
            const auto w=value.toObject();
            if(w["action"]=="push")actions<<w;
            if(w["action"]=="back")++back;
        }
        QCOMPARE(back,depth==1?0:1);
        if(depth==4){
            QVERIFY(actions.isEmpty());
            const auto media=doc.widgetById("media");
            QCOMPARE(media["type"].toString(),QString("image"));
            if(!media["videoId"].toString().isEmpty()){
                ++videos;
                const auto position=[&]{return window.preview.frameContext().value("videoMs").toInteger(-1);};
                QTRY_VERIFY_WITH_TIMEOUT(position()>400,10000);
                if(doc.project()["example"]=="album"){
                    auto progress=window.findChild<QProgressBar*>("videoProgress");
                    QVERIFY(progress&&!progress->isHidden());
                    QTRY_VERIFY_WITH_TIMEOUT(progress->value()>400,2000);
                    if(!output.isEmpty())QVERIFY(window.grab().save(output+"/"+id+"-window.png"));
                }
                QTRY_VERIFY_WITH_TIMEOUT(window.preview.image()!=image,5000);
                const auto beforePause=position();
                doc.pause();
                QTRY_VERIFY_WITH_TIMEOUT(window.preview.ready(),8000);
                const auto paused=window.preview.image();
                QTest::qWait(220);
                QCOMPARE(window.preview.image(),paused);
                doc.run();
                QTRY_VERIFY_WITH_TIMEOUT(position()>beforePause+100,5000);
                QTRY_VERIFY_WITH_TIMEOUT(window.preview.image()!=paused,5000);
                if(!output.isEmpty())QVERIFY(window.preview.image().save(output+"/"+id+"-play.png"));
                return;
            }
            if(media["frames"].toArray().isEmpty()){++stills;return;}
            ++animated;
            QTRY_VERIFY_WITH_TIMEOUT(window.preview.image()!=image,4000);
            doc.pause();
            QTRY_VERIFY_WITH_TIMEOUT(window.preview.ready(),8000);
            const auto paused=window.preview.image();
            QTest::qWait(media["frameMs"].toInt()+60);
            QCOMPARE(window.preview.image(),paused);
            doc.run();QTRY_VERIFY_WITH_TIMEOUT(window.preview.ready(),8000);
            return;
        }
        QVERIFY(!actions.isEmpty());
        for(const auto &action:actions){
            press(window,action,action["target"].toString(),depth+1);
            if(QTest::currentTestFailed())return;
            visit(window,depth+1);
            if(QTest::currentTestFailed())return;
            press(window,doc.widgetById("header/back"),id,depth);
            if(QTest::currentTestFailed())return;
        }
    }
private slots:
    void initTestCase(){
        QVERIFY(home.isValid());
        QApplication::setAttribute(Qt::AA_DontUseNativeDialogs);
        QSettings::setDefaultFormat(QSettings::IniFormat);
        QSettings::setPath(QSettings::IniFormat,QSettings::UserScope,home.path());
        QCoreApplication::setOrganizationName("StudioQA");QCoreApplication::setApplicationName("AlbumQA");
    }
    void invalidMovie(){
        QTemporaryDir input;QVERIFY(input.isValid());
        QFile file(input.filePath("作品-预告.mp4"));
        QVERIFY(file.open(QIODevice::WriteOnly));file.write("invalid");file.close();
        QString error;
        QVERIFY(mediaProject(input.path(),&error).isEmpty());
        QVERIFY(error.contains("作品-预告.mp4"));
    }
    void importedAlbumNeedsSave(){
        QTemporaryDir input;QVERIFY(input.isValid());
        QImage photo(110,160,QImage::Format_RGB32);photo.fill(QColor("#365888"));
        QVERIFY(photo.save(input.filePath("示例-海报.jpg")));
        Window window;window.show();
        auto &doc=window.doc;
        auto action=[&](const QString &title)->QAction*{
            for(auto item:window.findChildren<QAction*>())if(item->text()==title)return item;
            return nullptr;
        };
        auto create=action("从素材目录创建四级影集…"),fresh=action("新建");
        QVERIFY(create&&fresh);
        auto importAlbum=[&]{
            QTimer::singleShot(0,&window,[&]{
                auto picker=qobject_cast<QFileDialog*>(QApplication::activeModalWidget());
                if(!picker)return;
                picker->setDirectory(input.path());
                picker->QDialog::accept();
            });
            create->trigger();
        };
        auto answer=[&](QMessageBox::StandardButton choice){
            QTimer::singleShot(0,&window,[choice]{
                auto box=qobject_cast<QMessageBox*>(QApplication::activeModalWidget());
                if(!box)return;
                if(auto button=box->button(choice))button->click();
                else box->reject();
            });
        };
        const auto path=home.filePath("saved.lvgs");
        QString error;
        QVERIFY(doc.save(path,&error));
        importAlbum();
        QVERIFY(doc.project()["example"]=="album");
        QVERIFY(doc.path().isEmpty()&&doc.dirty()&&!doc.undo.canUndo());
        QVERIFY(window.windowTitle().startsWith("* "));
        const auto album=doc.project();
        answer(QMessageBox::Cancel);QVERIFY(!window.close());
        answer(QMessageBox::Cancel);fresh->trigger();QCOMPARE(doc.project(),album);
        answer(QMessageBox::Cancel);QVERIFY(!window.openPath(path));QCOMPARE(doc.project(),album);
        answer(QMessageBox::Discard);fresh->trigger();QVERIFY(!doc.dirty());
        importAlbum();
        QVERIFY(doc.addPage());doc.undo.undo();
        QVERIFY(doc.dirty()&&!doc.undo.canUndo());
        QVERIFY(!doc.save(home.filePath("missing/no.lvgs"),&error));QVERIFY(doc.dirty());
        QVERIFY2(doc.save(home.filePath("album.lvgs"),&error),qPrintable(error));
        QVERIFY(!doc.dirty());
        doc.undo.redo();QVERIFY(doc.dirty());doc.undo.undo();QVERIFY(!doc.dirty());
        QVERIFY(window.openPath(path));QVERIFY(!doc.dirty());
    }
    void playbackRate(){
        const auto path=qEnvironmentVariable("STUDIO_ALBUM");
        if(path.isEmpty()||!qEnvironmentVariableIsSet("STUDIO_PROFILE_PLAYBACK"))
            QSKIP("Set STUDIO_ALBUM and STUDIO_PROFILE_PLAYBACK to time all local MP4 clips.");
        Window window;window.resize(1350,810);window.show();
        auto &doc=window.doc;auto &preview=window.preview;
        QString error;QVERIFY2(doc.open(path,&error),qPrintable(error));
        doc.setZoom(100);
        for(auto version:QStringList{"8.4.0","9.5.0"}){
            if(doc.version()!=version)QVERIFY(doc.changeProject({{"lvgl",version}}));
            int movies=0;
            for(auto value:doc.project()["pages"].toArray()){
                const auto page=value.toObject();
                bool movie=false;
                for(auto w:page["widgets"].toArray())if(!w.toObject().value("videoId").toString().isEmpty())movie=true;
                if(!movie)continue;
                ++movies;const auto id=page["id"].toString();
                QVERIFY(doc.switchPage(id));doc.run();
                const auto time=[&]{
                    auto ctx=preview.frameContext();
                    return ctx["page"]==id?ctx["videoMs"].toInt(-1):-1;
                };
                QTRY_VERIFY_WITH_TIMEOUT(time()>=400,12000);
                // Count only native responses with a new media timestamp.
                // Use the normal event loop rather than QtTest's polling sleep.
                QEventLoop loop;
                QList<qint64> gaps;QElapsedTimer clock;clock.start();
                int lastPosition=time();qint64 last=0;
                connect(&preview,&Preview::presented,&loop,[&]{
                    const auto position=time();
                    if(position<0||position==lastPosition)return;
                    const auto now=clock.nsecsElapsed();
                    if(last)gaps<<now-last;
                    last=now;lastPosition=position;
                });
                QTimer::singleShot(3000,&loop,&QEventLoop::quit);loop.exec();
                QVERIFY(!gaps.isEmpty());
                qint64 sum=0;for(auto ns:gaps)sum+=ns;
                std::sort(gaps.begin(),gaps.end());
                qInfo()<<version<<id<<gaps.size()<<"intervals, fps"<<1e9*gaps.size()/sum
                       <<"P95 ms"<<gaps[(gaps.size()*95-1)/100]/1e6;
                doc.stop(false);
            }
            QCOMPARE(movies,3);
        }
    }
    void navigation_data(){
        QTest::addColumn<QString>("version");
        QTest::newRow("8.4")<<QString("8.4.0");QTest::newRow("9.5")<<QString("9.5.0");
    }
    void navigation(){
        QFETCH(QString,version);
        visited.clear();stills=animated=videos=0;output.clear();
        Window window;window.resize(1350,810);window.show();
        auto &doc=window.doc;
        QSignalSpy faults(&window.preview,&Preview::fault);
        QString error;
        const auto path=qEnvironmentVariable("STUDIO_ALBUM");
        if(path.isEmpty()){
            // Deterministic offline fixture. No private source images in the tests.
            QTemporaryDir input;QVERIFY(input.isValid());
            QImage photo(110,160,QImage::Format_RGB32);photo.fill(QColor("#365888"));
            const auto jpg=input.filePath("示例-海报.jpg");QVERIFY(photo.save(jpg));
            QFile gif(input.filePath("示例-动图.gif"));QVERIFY(gif.open(QIODevice::WriteOnly));
            const auto raw=QByteArray::fromHex(
                "47494638396101000100800000ff00000000ff"
                "21f904000a0000002c0000000001000100000202440100"
                "21f904000a0000002c00000000010001000002024c01003b");
            QCOMPARE(gif.write(raw),raw.size());gif.close();
            auto data=mediaProject(input.path(),&error);
            QVERIFY2(!data.isEmpty(),qPrintable(error));
            auto dark=albumForAppearance(data,true);
            QCOMPARE(albumForAppearance(data,false),data);
            QVERIFY(dark["pages"].toArray().first().toObject()["bg"]!=data["pages"].toArray().first().toObject()["bg"]);
            QVERIFY(doc.load(dark,&error));
            QVERIFY(doc.load(data,&error));
            auto replacement=imageReplacement(gif.fileName(),{20,12},&error);
            QCOMPARE(replacement.value("frames").toArray().size(),1);
            QCOMPARE(replacement.value("frameMs").toInt(),100);
            replacement=imageReplacement(jpg,{20,12},&error);
            QCOMPARE(replacement.value("frameMs").toInt(),0);
            QVERIFY(replacement.value("frames").toArray().isEmpty());
            QVERIFY(mediaProject(input.path(),&error,[](int,int,const QString &){return false;}).isEmpty());
            QVERIFY(error.isEmpty());
        }else{
            QVERIFY2(doc.open(path,&error),qPrintable(error));
            if(version=="8.4.0"){
                window.findChild<QAction*>("appearance_dark")->trigger();
                QVERIFY2(doc.load(albumForAppearance(doc.project(),true),&error),qPrintable(error));
            }else window.findChild<QAction*>("appearance_light")->trigger();
            output=QCoreApplication::applicationDirPath()+"/evidence/album-"+version;
            QVERIFY(QDir().mkpath(output));
        }
        if(doc.version()!=version)QVERIFY(doc.changeProject({{"lvgl",version}}));
        doc.setZoom(qMin(200,64000/doc.size().width()));
        auto original=doc.project();doc.run();
        visit(window,1);
        if(QTest::currentTestFailed())return;
        QCOMPARE(doc.stackDepth(),1);
        QCOMPARE(visited.size(),original["pages"].toArray().size());
        QVERIFY(window.findChild<QProgressBar*>("videoProgress")->isHidden());
        QCOMPARE(stills,path.isEmpty()?1:10);
        QCOMPARE(animated,path.isEmpty()?1:8);
        QCOMPARE(videos,original.value("videos").toArray().size());
        if(!path.isEmpty()&&videos){
            QCOMPARE(videos,3);
            QCOMPARE(visited.size(),38);
        }
        doc.stop(false);QCOMPARE(doc.pageId(),QString("home"));
        QVERIFY(doc.project()==original);QCOMPARE(faults.size(),0);
        qInfo()<<"Visited"<<visited.size()<<"pages,"<<stills<<"stills,"<<animated<<"animations,"<<videos<<"videos";
    }
};
QTEST_MAIN(AlbumTests)
#include "album_tests.moc"
