import LunaschalCore
import SwiftUI
import UIKit

/// What the share sheet is handed: the entry's text and any photo files.
struct SharePayload: Identifiable {
    let id = UUID()
    let items: [Any]
}

/// The system share sheet over items gathered asynchronously, which
/// `ShareLink` cannot wait for.
struct ShareSheet: UIViewControllerRepresentable {
    let payload: SharePayload

    func makeUIViewController(context: Context) -> UIActivityViewController {
        UIActivityViewController(activityItems: payload.items, applicationActivities: nil)
    }

    func updateUIViewController(_ controller: UIActivityViewController, context: Context) {}
}

@MainActor
extension CaptureModel {
    /// A photo's file under a name with an extension, so the receiving app
    /// knows it is a picture. The cached copy is linked, not duplicated.
    /// Nil when it is neither cached nor downloadable right now.
    func shareableFile(_ item: JournalAttachmentItem) async -> URL? {
        guard let source = await journalMediaFile(item) else { return nil }
        let folder = FileManager.default.temporaryDirectory
            .appendingPathComponent("share-" + item.id, isDirectory: true)
        let named = folder.appendingPathComponent(JournalShare.fileName(for: item))
        try? FileManager.default.removeItem(at: folder)
        do {
            try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
            if (try? FileManager.default.linkItem(at: source, to: named)) == nil {
                try FileManager.default.copyItem(at: source, to: named)
            }
        } catch { return nil }
        return named
    }

    /// Puts the photo on the clipboard as an image, which every app that
    /// takes a pasted picture accepts (a HEIC file would not be).
    @discardableResult
    func copyPhoto(_ item: JournalAttachmentItem) async -> Bool {
        guard let file = await journalMediaFile(item),
              let image = await Task.detached(operation: { UIImage(contentsOfFile: file.path) }).value
        else { return false }
        UIPasteboard.general.image = image
        return true
    }

    func entryShareText(_ record: SyncChange) -> String {
        JournalShare.text(title: record.data?["title"]?.string,
                          content: record.data?["content"]?.string ?? "",
                          createdAt: JournalTimestamp.parse(record.data?["createdAt"]?.string))
    }

    /// The entry's text followed by its photos; a photo that cannot be had
    /// right now (offline, never downloaded) is left out rather than waited on.
    func entrySharePayload(_ record: SyncChange) async -> SharePayload {
        var items: [Any] = []
        let text = entryShareText(record)
        if !text.isEmpty { items.append(text) }
        for photo in (journalAttachments[record.id] ?? []) where photo.media == .image {
            if let url = await shareableFile(photo) { items.append(url) }
        }
        return SharePayload(items: items)
    }
}

/// Copy and Share for one journal entry, shared by the feed card's press
/// menu and the entry screen's toolbar.
struct EntryShareButtons: View {
    @ObservedObject var model: CaptureModel
    let record: SyncChange
    @Binding var sharing: SharePayload?

    var body: some View {
        let text = model.entryShareText(record)
        Button { UIPasteboard.general.string = text } label: { Label("Copy Text", systemImage: "doc.on.doc") }
            .disabled(text.isEmpty)
        Button {
            Task { sharing = await model.entrySharePayload(record) }
        } label: { Label("Share…", systemImage: "square.and.arrow.up") }
    }
}

/// Copy and Share for one photo, for a thumbnail's press menu.
struct PhotoShareButtons: View {
    @ObservedObject var model: CaptureModel
    let photo: JournalAttachmentItem
    @Binding var sharing: SharePayload?

    var body: some View {
        Button { Task { await model.copyPhoto(photo) } } label: { Label("Copy Photo", systemImage: "doc.on.doc") }
        Button {
            Task { if let url = await model.shareableFile(photo) { sharing = SharePayload(items: [url]) } }
        } label: { Label("Share…", systemImage: "square.and.arrow.up") }
    }
}
