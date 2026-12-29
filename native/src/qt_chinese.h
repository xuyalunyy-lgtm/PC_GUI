#pragma once

#include <QHash>
#include <QSet>
#include <QTranslator>

namespace studio {
// The portable build does not ship Qt's translation catalog. Limit this
// fallback to stock UI contexts, leaving shortcuts and project data alone.
class ChineseQtTranslator final : public QTranslator {
public:
    bool isEmpty() const override { return false; }

    QString translate(const char *context, const char *source, const char * = nullptr,
                      int = -1) const override
    {
        static const QSet<QByteArray> contexts{
            "QPlatformTheme", "QWindowsTheme", "QDialogButtonBox", "QMessageBox", "QInputDialog",
            "QProgressDialog", "QLineEdit", "QWidgetTextControl", "QAbstractSpinBox",
            "QUndoStack", "QUndoGroup", "QDockWidget", "QToolBar", "QTabBar", "QScrollBar",
            "QFileDialog", "QFileSystemModel", "QFileIconProvider", "QAbstractFileIconProvider",
            "QIODevice", "QImageReader", "QProcess"
        };
        if(!context || !source || !contexts.contains(context)) return {};
        static const QHash<QByteArray, QString> labels{
            {"OK","确定"}, {"Cancel","取消"}, {"Close","关闭"}, {"Apply","应用"},
            {"Help","帮助"}, {"Reset","重置"}, {"Restore Defaults","恢复默认值"},
            {"&Yes","是"}, {"Yes","是"}, {"&No","否"}, {"No","否"},
            {"Yes to &All","全部确认"}, {"N&o to All","全部拒绝"},
            {"Retry","重试"}, {"Abort","中止"}, {"Ignore","忽略"},
            {"Open","打开"}, {"Save","保存"}, {"Save All","全部保存"}, {"Discard","不保存"},
            {"Show Details...","显示详情…"}, {"Hide Details...","隐藏详情…"},
            {"Enter a value:","请输入数值"},

            {"&Undo","撤销"}, {"&Redo","重做"}, {"Cu&t","剪切"}, {"&Copy","复制"},
            {"&Paste","粘贴"}, {"Delete","删除"}, {"Select All","全选"}, {"&Select All","全选"},
            {"Clear","清空"}, {"Clear text","清空文字"}, {"Copy &Link Location","复制链接地址"},
            {"&Step up","增大数值"}, {"Step &down","减小数值"},
            {"Undo","撤销"}, {"Redo","重做"}, {"Undo %1","撤销%1"}, {"Redo %1","重做%1"},
            {"Float","浮动"}, {"Dock","停靠"}, {"Closes the dock widget","关闭面板"},
            {"Undocks and re-attaches the dock widget","切换面板的浮动和停靠状态"},
            {"Close Tab","关闭标签页"}, {"Scroll Left","向左滚动"}, {"Scroll Right","向右滚动"},
            {"Scroll here","滚动到此处"}, {"Left edge","最左侧"}, {"Right edge","最右侧"},
            {"Top","顶部"}, {"Bottom","底部"}, {"Page left","向左翻页"}, {"Page right","向右翻页"},
            {"Page up","向上翻页"}, {"Page down","向下翻页"}, {"Scroll left","向左滚动"},
            {"Scroll right","向右滚动"}, {"Scroll up","向上滚动"}, {"Scroll down","向下滚动"},

            // Used when the platform has no native file picker.
            {"&Open","打开"}, {"&Save","保存"}, {"&Choose","选择"}, {"Save As","另存为"},
            {"Look in:","查找位置"}, {"Directory:","文件夹"}, {"File &name:","文件名"},
            {"Files of type:","文件类型"}, {"All Files (*)","所有文件 (*)"},
            {"Find Directory","选择文件夹"}, {"Directories","文件夹"}, {"Files","文件"},
            {"&Rename","重命名"}, {"&Delete","删除"}, {"Show &hidden files","显示隐藏文件"},
            {"&New Folder","新建文件夹"}, {"New Folder","新建文件夹"},
            {"Create a New Folder","新建文件夹"}, {"Create New Folder","新建文件夹"},
            {"Back","后退"}, {"Forward","前进"}, {"Go back","后退"}, {"Go forward","前进"},
            {"Parent Directory","上级文件夹"}, {"Go to the parent directory","返回上级文件夹"},
            {"Detail View","详细信息"}, {"List View","列表"}, {"Sidebar","侧边栏"},
            {"Change to detail view mode","切换到详细信息视图"}, {"Change to list view mode","切换到列表视图"},
            {"List of places and bookmarks","位置和书签"}, {"Show ","显示"},
            {"Name","名称"}, {"Size","大小"}, {"Type","类型"}, {"Date Modified","修改日期"},
            {"My Computer","此电脑"}, {"Drive","驱动器"}, {"File Folder","文件夹"},
            {"File","文件"}, {"Shortcut","快捷方式"}, {"%1 File","%1 文件"},
            {"%1 already exists.\nDo you want to replace it?","%1 已存在。\n是否替换？"},
            {"%1\nDirectory not found.\nPlease verify the correct directory name was given.",
             "%1\n找不到该文件夹，请检查文件夹名称。"},
            {"%1\nFile not found.\nPlease verify the correct file name was given.",
             "%1\n找不到该文件，请检查文件名。"},
            {"'%1' is write protected.\nDo you want to delete it anyway?","“%1”受写保护。\n仍要删除吗？"},
            {"Are you sure you want to delete '%1'?","确定要删除“%1”吗？"},
            {"Could not delete directory.","无法删除文件夹。"},

            {"File not found","找不到文件"}, {"No such file or directory","找不到文件或目录"},
            {"Permission denied","没有访问权限"}, {"Unknown error","未知错误"},
            {"Unsupported image format","不支持此图片格式"}, {"Unable to read image data","无法读取图片数据"},
            {"Process failed to start","进程启动失败"}, {"Process failed to start: %1","进程启动失败（%1）"},
            {"Process crashed","进程异常退出"}, {"No program defined","未指定程序"},
            {"Error reading from process","读取进程数据失败"}, {"Error writing to process","写入进程数据失败"}
        };
        return labels.value(source);
    }
};
}
