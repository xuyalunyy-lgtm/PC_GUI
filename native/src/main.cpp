#include "window.h"
#include "exporter.h"
#include "media.h"
#include "qt_chinese.h"
#include <QApplication>
#include <QAction>
#include <QFileInfo>
#include <QDir>
#include <QDockWidget>
#include <QStyleFactory>
#include <QTextStream>
#include <QSettings>
#include <QTemporaryDir>

int main(int argc,char **argv) {
    QApplication app(argc,argv);
    studio::ChineseQtTranslator qtChinese;
    app.installTranslator(&qtChinese);
    app.setOrganizationName("LVGLStudio");
    app.setApplicationName("LVGL Studio Preview");
    app.setApplicationDisplayName("LVGL 界面设计器");
    app.setStyle(QStyleFactory::create("Fusion"));
    QStringList args=app.arguments();
    if(args.size()==4&&args[1]=="--convert-project"){
        QString error;
        if(QFileInfo::exists(args[3])){
            QTextStream(stderr)<<"目标文件已存在，请指定新文件名。"<<Qt::endl;return 1;
        }
        studio::Document doc;
        if(!doc.open(args[2],&error)||!doc.save(args[3],&error)){
            QTextStream(stderr)<<error<<Qt::endl;return 1;
        }
        return 0;
    }
    if(args.size()==4&&args[1]=="--make-album"){
        QString error;
        if(QFileInfo::exists(args[3])){
            QTextStream(stderr)<<"请指定新的示例文件名。"<<Qt::endl;return 1;
        }
        auto project=studio::mediaProject(args[2],&error);
        studio::Document doc;
        if(project.isEmpty()||!doc.load(project,&error)||!doc.save(args[3],&error)){
            QTextStream(stderr)<<error<<Qt::endl;return 1;
        }
        QTextStream(stdout)<<doc.project()["pages"].toArray().size()<<" pages"<<Qt::endl;
        return 0;
    }
    if(args.size()==2&&args[1]=="--self-test"){
        QTemporaryDir scratch;
        if(!scratch.isValid())return 2;
        QSettings::setDefaultFormat(QSettings::IniFormat);
        QSettings::setPath(QSettings::IniFormat,QSettings::UserScope,scratch.path());
        studio::Window window;
        QTimer::singleShot(25000,&app,[]{QCoreApplication::exit(3);});
        QObject::connect(&window.preview,&studio::Preview::fault,&app,[]{QCoreApplication::exit(4);});
        QObject::connect(&window.preview,&studio::Preview::presented,&app,[&]{
            if(window.preview.image().size()!=window.doc.size()){app.exit(5);return;}
            if(window.preview.version()=="9.5.0")
                QTimer::singleShot(0,&window,[&]{window.doc.changeProject({{"lvgl","8.4.0"}});});
            else app.exit(0);
        });
        window.show();return app.exec();
    }
    if(args.size()==3&&args[1]=="--verify"){
        studio::Document doc;
        QString error;
        if(!doc.open(args[2],&error)){
            QTextStream(stderr)<<error<<Qt::endl;return 1;
        }
        studio::Verifier verifier;
        QObject::connect(&verifier,&studio::Verifier::progress,&app,[](const QString &message){
            QTextStream(stdout)<<message<<Qt::endl;
        });
        QObject::connect(&verifier,&studio::Verifier::completed,&app,[&](bool ok,const QString &message){
            QTextStream(ok?stdout:stderr)<<message<<Qt::endl;
            app.exit(ok?0:2);
        });
        QTimer::singleShot(0,&verifier,[&]{verifier.start(doc);});
        return app.exec();
    }
    if(args.size()==4&&args[1]=="--export"){
        studio::Document doc;
        QString error;
        if(!doc.open(args[2],&error)||!studio::exportFirmware(doc.project(),args[3],&error)){
            QTextStream(stderr)<<error<<Qt::endl;return 1;
        }
        return 0;
    }
    const bool resources=args.size()>1&&args.last()=="--resources";
    if(resources)args.removeLast();
    studio::Window window;
    const bool simulateAlbum=args.size()==2&&args[1]=="--simulate-album";
    if(args.size()==2&&(args[1]=="--run-album"||simulateAlbum)){
        if(!window.runAlbum())return 1;
    }else if(args.size()==2&&!window.openPath(args[1]))return 1;
    window.show();
    if(resources){
        if(auto panel=window.findChild<QDockWidget*>("resourceAnalysis")){
            panel->show();panel->raise();
        }
    }
    if(simulateAlbum){
        auto action=window.findChild<QAction*>("openSimulator");
        if(!action)return 2;
        QTimer::singleShot(0,action,&QAction::trigger);
    }
    return app.exec();
}
