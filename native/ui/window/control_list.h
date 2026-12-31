#pragma once
class QListWidget;

namespace studio {
class Document;
QListWidget *createCatalog();
void setupLayerDelegate(QListWidget *layers, Document &doc);
} // namespace studio
