#include "document.h"
#include "catalog.h"
#include "scene.h"

#include <QRect>
#include <functional>

namespace studio {
namespace {
QString parentOf(const QString &path){return path.section('/',0,-2);}
QString leafOf(const QString &path){return path.section('/',-1);}
QString childOf(const QString &path,const QString &id){return path.isEmpty()?id:path+"/"+id;}
int find(const QJsonArray &items,const QString &id){
    for(int i=0;i<items.size();++i)if(items.at(i).toObject()["id"]==id)return i;
    return -1;
}
QJsonObject lookup(QJsonArray items,QString id){int idx=find(items,id);return idx<0?QJsonObject{}:items.at(idx).toObject();}
void merge(QJsonObject &w,const QJsonObject &patch){
    for(auto it=patch.begin();it!=patch.end();++it)w[it.key()]=it.value();
}
// A write that crosses an instance boundary is always stored at the outer
// instance. Only an explicit publish operation can reach the definition.
bool patchNode(QJsonObject &host,QString path,const QJsonObject &fields){
    if(path.isEmpty()){
        if(host.value("type")=="component"&&fields["type"]=="container"){
            host.remove("overrides");host.remove("componentId");
        }
        merge(host,fields);return true;
    }
    if(host.value("type")=="component"){
        auto overrides=host.value("overrides").toObject();auto patch=overrides.value(path).toObject();
        merge(patch,fields);overrides[path]=patch;host["overrides"]=overrides;
        return true;
    }
    auto items=host.value("widgets").toArray();int row=find(items,path.section('/',0,0));
    if(row<0)return false;
    auto child=items.at(row).toObject();
    if(!patchNode(child,path.section('/',1),fields))return false;
    items[row]=child;host["widgets"]=items;return true;
}
QJsonObject withPage(const QJsonObject &source,const QJsonObject &page){
    auto pages=source["pages"].toArray();int row=find(pages,page["id"].toString());
    if(row<0)return {};
    pages[row]=page;auto updated=source;updated["pages"]=pages;return updated;
}
QStringList rootsOf(const QStringList &selection){
    const QSet<QString> all(selection.cbegin(),selection.cend());QStringList result;
    for(const auto &path:selection){
        auto parent=parentOf(path);
        while(!parent.isEmpty()&&!all.contains(parent))parent=parentOf(parent);
        if(parent.isEmpty())result<<path;
    }
    return result;
}
QRect bounds(const QJsonObject &w){
    return {w["x"].toInt(),w["y"].toInt(),w["w"].toInt(),w["h"].toInt()};
}
}
QJsonObject Document::sourceWidget(const QString &path) const {
    auto node=page();
    if(path.isEmpty())return node;
    QList<QJsonObject> patches;
    const auto parts=path.split('/');
    for(int i=0;i<parts.size();++i){
        auto items=node.value("widgets").toArray();
        if(node.value("type")=="component"){
            auto def=lookup(data["components"].toArray(),node.value("componentId").toString());
            items=def.value("widgets").toArray();
            patches.prepend(node.value("overrides").toObject().value(parts.mid(i).join('/')).toObject());
        }
        node=lookup(items,parts.at(i));
        if(node.isEmpty())return {};
    }
    for(auto &patch:patches)merge(node,patch);
    return node;
}
QString Document::instanceParent(const QString &path) const{
    auto ancestor=parentOf(path);QString instance;
    while(!ancestor.isEmpty()){
        if(kindOf(widgetById(ancestor))=="component")instance=ancestor;
        ancestor=parentOf(ancestor);
    }
    return instance;
}
QStringList Document::componentUsers(const QString &definition) const{
    QStringList paths;
    for(auto item:resolved["pages"].toArray()){
        auto pg=item.toObject();
        QHash<QString,QString> names;
        names.insert({},pg.value("name").toString());
        for(auto object:pg.value("widgets").toArray()){
            const auto w=object.toObject();
            const auto type=kindOf(w);
            if(!isGroup(type))continue;
            const auto id=w["id"].toString();
            const auto path=names.value(parentOf(id))+" / "+layerName(w);
            names.insert(id,path);
            if(type=="component"&&w["componentId"]==definition)paths.append(path);
        }
    }
    return paths;
}
bool Document::applyEdits(const QHash<QString,QJsonObject> &changes,const QString &title){
    auto pg=page();
    for(auto it=changes.begin();it!=changes.end();++it){
        if(!positions.contains(it.key())||!patchNode(pg,it.key(),it.value()))return false;
    }
    return edit(withPage(data,pg),current,selected,title);
}
bool Document::changeWidget(const QJsonObject &fields){
    static const QSet<QString> blocked{"id","type","nodeKind","componentId","overrides","widgets"};
    for(auto key:fields.keys())if(blocked.contains(key))return false;
    return applyEdits({{selected,fields}},"修改控件");
}
bool Document::setPageLayout(const QJsonObject &fields){
    auto pg=page();
    static const QSet<QString> allowed{"layout","columns","align","justify","gap","padding","wrap","reverse"};
    for(auto key:fields.keys())if(!allowed.contains(key))return false;
    merge(pg,fields);return edit(withPage(data,pg),current,selected,"页面布局");
}
bool Document::canMove(const QString &id) const{
    const auto parent=parentOf(id);
    return instanceParent(id).isEmpty()&&sourceWidget(parent).value("layout").toString("absolute")=="absolute";
}
bool Document::moveSelection(QPoint delta){
    if(group.isEmpty()||delta.isNull()||state==Running)return false;
    QHash<QString,QJsonObject> changes;
    for(const auto &id:rootsOf(group)){
        if(!canMove(id)){emit message("自动布局子项请调整顺序，组件内部位置请先解除关联。");return false;}
        auto w=sourceWidget(id);
        changes[id]={{"x",w["x"].toInt()+delta.x()},{"y",w["y"].toInt()+delta.y()}};
    }
    return applyEdits(changes,"移动选区");
}
QRect Document::contentArea(const QString &parent) const{
    auto box=parent.isEmpty()?QRect(QPoint{},size()):bounds(widgetById(parent));
    int pad=sourceWidget(parent).value("padding").toInt();
    return box.adjusted(pad,pad,-pad,-pad);
}
bool Document::setAnchor(const QString &horizontal,const QString &vertical){
    if(selected.isEmpty()||!canMove(selected))return false;
    const auto area=contentArea(parentOf(selected)),r=bounds(selectedWidget());
    return changeWidget({{"anchorX",horizontal},{"anchorY",vertical},
        {"x",r.x()-area.x()-anchorOffset(horizontal,area.width(),r.width())},
        {"y",r.y()-area.y()-anchorOffset(vertical,area.height(),r.height())}});
}
bool Document::resizeSelection(QRect r){
    if(group.size()!=1||!canMove(selected)){emit message("该位置由布局或组件控制。");return false;}
    const auto source=sourceWidget(selected);const auto area=contentArea(parentOf(selected));
    return changeWidget({{"x",r.x()-area.x()-anchorOffset(source["anchorX"].toString(),area.width(),r.width())},
                         {"y",r.y()-area.y()-anchorOffset(source["anchorY"].toString(),area.height(),r.height())},
                         {"w",r.width()},{"h",r.height()},{"widthPercent",0},{"heightPercent",0}});
}
bool Document::alignSelection(Qt::AlignmentFlag edge){
    auto ids=rootsOf(group);
    if(ids.size()<2||state==Running)return false;
    QHash<QString,QJsonObject> changes;
    auto target=bounds(widgetById(ids.last()));
    for(const auto &id:ids){
        if(!canMove(id)){emit message("选区包含自动布局或组件子项，无法手动对齐。");return false;}
        auto source=sourceWidget(id);auto rect=bounds(widgetById(id));auto adjusted=rect;
        switch(edge){
            case Qt::AlignLeft:adjusted.moveLeft(target.left());break;
            case Qt::AlignRight:adjusted.moveRight(target.right());break;
            case Qt::AlignHCenter:adjusted.moveLeft(target.x()+(target.width()-rect.width())/2);break;
            case Qt::AlignTop:adjusted.moveTop(target.top());break;
            case Qt::AlignBottom:adjusted.moveBottom(target.bottom());break;
            case Qt::AlignVCenter:adjusted.moveTop(target.y()+(target.height()-rect.height())/2);break;
            default:return false;
        }
        changes[id]={{"x",source["x"].toInt()+adjusted.x()-rect.x()},{"y",source["y"].toInt()+adjusted.y()-rect.y()}};
    }
    return applyEdits(changes,"对齐选区");
}
bool Document::replaceSiblings(const QString &parent,const QJsonArray &a,const QString &id,const QString &title){
    if(!parent.isEmpty()&&(!instanceParent(parent).isEmpty()||kindOf(widgetById(parent))=="component")){
        emit message("组件结构受保护，请先解除关联。");return false;
    }
    auto pg=page();
    if(!patchNode(pg,parent,{{"widgets",a}}))return false;
    return edit(withPage(data,pg),current,id,title);
}
bool Document::insertItem(QJsonObject w){
    if(w.isEmpty())return false;
    auto parent=selected;
    if(!isGroup(kindOf(selectedWidget()))||kindOf(selectedWidget())=="component")parent=parentOf(selected);
    if(!instanceParent(selected).isEmpty())parent=parentOf(instanceParent(selected));
    auto space=sourceWidget(parent);auto a=space.value("widgets").toArray();
    auto size=parent.isEmpty()?this->size():bounds(widgetById(parent)).size();
    const int pad=space.value("padding").toInt();
    size-=QSize(pad*2,pad*2);
    const int width=qMin(w["w"].toInt(),size.width()),height=qMin(w["h"].toInt(),size.height());
    if(width<1||height<1){emit message("容器内部没有可用空间。");return false;}
    w["x"]=qMin(14,qMax(0,size.width()-width));
    w["y"]=(14+int(a.size())*23)%qMax(1,size.height()-height+1);
    w["w"]=width;w["h"]=height;
    a.append(w);return replaceSiblings(parent,a,childOf(parent,w.value("id").toString()),"添加控件");
}
bool Document::addWidget(const QString &type){return insertItem(newControl(type,nextId(type)));}
bool Document::insertComponent(const QString &id){
    auto def=lookup(data.value("components").toArray(),id);
    if(def.isEmpty())return false;
    auto w=def.value("root").toObject();
    if(w.isEmpty()){
        w=newControl("custom_container","root");w.remove("widgets");
        w["layout"]="row";w["align"]="center";w["w"]=320;w["h"]=64;
    }
    w["id"]=nextId("instance");w["type"]="component";w["componentId"]=id;
    return insertItem(w);
}
bool Document::updateDefinition(const QString &id,const QString &name,const QJsonArray &widgets){
    auto defs=data.value("components").toArray();
    int row=find(defs,id);
    if(row<0||state==Running)return false;
    auto def=defs.at(row).toObject();
    def["name"]=name.trimmed();def["widgets"]=widgets;
    if(def==defs.at(row))return true;
    defs[row]=def;
    auto next=data;next["components"]=defs;
    // Revalidate every instance before replacing the document. A removed or
    // regrouped child may still have overrides in a different page.
    if(!edit(next,current,selected,"编辑组件定义"))return false;
    auto reserve=[&](auto &&self,const QJsonArray &children)->void{
        for(auto child:children){
            const auto w=child.toObject();
            reservedIds.insert(w["id"].toString());
            if(w.contains("widgets"))self(self,w["widgets"].toArray());
        }
    };
    reserve(reserve,widgets);
    return true;
}
bool Document::removeDefinition(const QString &id){
    auto defs=data.value("components").toArray();
    int row=find(defs,id);
    if(row<0)return false;
    defs.removeAt(row);
    auto next=data;next["components"]=defs;
    return edit(next,current,selected,"移除组件定义");
}
bool Document::removeWidget(){
    auto ids=rootsOf(group);
    if(ids.isEmpty())return false;
    QHash<QString,QSet<QString>> removals;
    for(auto &path:ids){
        if(!instanceParent(path).isEmpty()){emit message("请在“组件”中编辑定义，或先解除关联再删除内部控件。");return false;}
        removals[parentOf(path)].insert(leafOf(path));
    }
    auto parents=removals.keys();
    std::sort(parents.begin(),parents.end(),[](auto a,auto b){return a.size()>b.size();});
    auto pg=page();
    for(auto &parent:parents){
        auto host=pg;
        if(!parent.isEmpty())for(auto &part:parent.split('/'))host=lookup(host.value("widgets").toArray(),part);
        auto a=host.value("widgets").toArray();
        for(int i=a.size()-1;i>=0;--i)if(removals[parent].contains(a.at(i).toObject()["id"].toString()))a.removeAt(i);
        if(!patchNode(pg,parent,{{"widgets",a}}))return false;
    }
    return edit(withPage(data,pg),current,{},"删除选区");
}
bool Document::reorder(int direction){
    if(selected.isEmpty())return false;
    auto parent=parentOf(selected);auto a=sourceWidget(parent).value("widgets").toArray();
    int i=find(a,leafOf(selected)),j=i+direction;
    if(i<0||j<0||j>=a.size())return false;
    a.insert(j,a.takeAt(i));return replaceSiblings(parent,a,selected,"调整顺序");
}
bool Document::groupSelection(const QString &layout,const QString &name){
    auto ids=rootsOf(group);
    if(ids.isEmpty()){emit message("先在画布或图层中选择同一层级的控件。");return false;}
    auto parent=parentOf(ids.first());
    for(auto &id:ids)if(parentOf(id)!=parent||!instanceParent(id).isEmpty()){
        emit message("只能编组同一层级的独立控件。");return false;
    }
    if(!parent.isEmpty()&&kindOf(widgetById(parent))=="component")return false;
    auto host=sourceWidget(parent);auto siblings=host.value("widgets").toArray();
    QJsonArray children,remaining;QRect frame;int insertion=-1;
    for(const auto &id:ids)frame|=bounds(widgetById(id));
    QPoint origin=parent.isEmpty()?QPoint():bounds(widgetById(parent)).topLeft();
    int padding=host.value("padding").toInt();origin+=QPoint(padding,padding);
    QSet<QString> wanted(ids.begin(),ids.end());
    for(auto item:siblings){
        auto w=item.toObject();auto path=childOf(parent,w.value("id").toString());
        if(!wanted.contains(path)){remaining.append(item);continue;}
        if(insertion<0)insertion=remaining.size();
        auto r=bounds(widgetById(path));auto offset=r.topLeft()-frame.topLeft();
        w["x"]=offset.x();w["y"]=offset.y();w["w"]=r.width();w["h"]=r.height();
        w.remove("anchorX");w.remove("anchorY");w.remove("widthPercent");w.remove("heightPercent");children.append(w);
    }
    if(insertion<0)return false;
    if(layout=="row"||layout=="column"){
        int total=0;
        for(auto item:children)total+=item.toObject().value(layout=="row"?"w":"h").toInt();
        if(layout=="row")frame.setWidth(qMax(frame.width(),total));
        else frame.setHeight(qMax(frame.height(),total));
    }
    auto key=nextId(name.isEmpty()?"group":"instance");
    auto groupNode=makeWidget(key,"container",QRect(frame.topLeft()-origin,frame.size()));
    groupNode["opacity"]=0;groupNode["layout"]=layout;groupNode["gap"]=0;groupNode["columns"]=2;
    auto next=data;
    if(!name.isEmpty()){
        auto defId=nextId("component");auto defs=data.value("components").toArray();
        defs.append(QJsonObject{{"id",defId},{"name",name},{"widgets",children},{"root",groupNode}});
        next["components"]=defs;groupNode["type"]="component";groupNode["componentId"]=defId;
    }else groupNode["widgets"]=children;
    remaining.insert(insertion,groupNode);
    auto pg=page();if(!patchNode(pg,parent,{{"widgets",remaining}}))return false;
    return edit(withPage(next,pg),current,childOf(parent,key),name.isEmpty()?"创建布局容器":"创建组件");
}
bool Document::detachComponent(){
    if(kindOf(selectedWidget())!="component"||!instanceParent(selected).isEmpty())return false;
    auto instance=sourceWidget(selected);
    auto def=lookup(data["components"].toArray(),instance.value("componentId").toString());
    QJsonObject replacement{{"type","container"},{"widgets",def.value("widgets")}};
    auto overrides=instance.value("overrides").toObject();
    for(auto key:overrides.keys())if(!patchNode(replacement,key,overrides.value(key).toObject()))return false;
    return applyEdits({{selected,replacement}},"解除组件关联");
}
bool Document::clearOverride(){
    auto parent=instanceParent(selected);
    if(parent.isEmpty())return false;
    auto overrides=sourceWidget(parent).value("overrides").toObject();
    overrides.remove(selected.mid(parent.size()+1));
    return applyEdits({{parent,{{"overrides",overrides}}}},"恢复组件默认值");
}
bool Document::publishOverride(){
    auto parent=instanceParent(selected);
    if(parent.isEmpty())return false;
    auto instance=sourceWidget(parent);auto overrides=instance.value("overrides").toObject();
    auto path=selected.mid(parent.size()+1);auto patch=overrides.take(path).toObject();
    if(patch.isEmpty()){emit message("当前子项还没有实例修改。");return false;}
    auto defs=data["components"].toArray();int row=find(defs,instance.value("componentId").toString());
    if(row<0)return false;
    auto def=defs.at(row).toObject();if(!patchNode(def,path,patch))return false;
    defs[row]=def;
    auto pg=page();if(!patchNode(pg,parent,{{"overrides",overrides}}))return false;
    auto next=withPage(data,pg);next["components"]=defs;return edit(next,current,selected,"更新组件定义");
}
}
