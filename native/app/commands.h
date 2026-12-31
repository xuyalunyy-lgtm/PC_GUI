#pragma once

#include <QJsonObject>
#include <QStringList>
#include <functional>

namespace studio {
// What one command line mode did with a project file. studio-cli and the
// modes of the editor run the same functions, so both give the same answer.
struct CommandResult {
    enum Status {
        Done,
        Unreadable, // the project file cannot be opened or is not valid
        Failed,     // the operation failed
        Different,  // verification compared the pages and found a difference
    };
    Status status = Done;
    QString message;  // for people: the reason if it failed, or else the summary
    QJsonObject data; // for programs: what --json prints, under stable keys
    bool ok() const { return status == Done; }
};

// The checks of opening the project in the editor, then every export target.
CommandResult validateProject(const QString &path);
CommandResult listTargets(const QString &path);
// As exportTargets(): every target in directory/<name>, a project without
// targets in directory itself. With names, only those targets.
CommandResult exportProject(const QString &path, const QString &directory, const QStringList &targets = {});
// Flash and UI RAM at the start page, of the project or of one target.
CommandResult estimateProject(const QString &path, const QString &target = {});
// Page by page against the compiled export. Runs an event loop until the
// verifier is done, so call it from the main thread. progress gets a line
// for every step.
CommandResult verifyProject(const QString &path, const QString &target = {},
                            const std::function<void(const QString &)> &progress = {});
} // namespace studio
