import Foundation

/// What a journal entry or one of its photos becomes when it leaves the app
/// through Copy or the share sheet.
public enum JournalShare {
    /// The entry as plain text: its title, when it was written, then its body.
    /// An entry with no words at all has nothing to copy and returns "".
    public static func text(title: String?, content: String, createdAt: Date?,
                            timeZone: TimeZone = .current, locale: Locale = .current) -> String {
        let title = title?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        let body = content.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !title.isEmpty || !body.isEmpty else { return "" }
        var head: [String] = []
        if !title.isEmpty { head.append(title) }
        if let createdAt {
            let format = DateFormatter()
            format.locale = locale
            format.timeZone = timeZone
            // A fixed pattern: the date styles render differently on every
            // platform (narrow spaces, "at"), and this text is pasted elsewhere.
            format.dateFormat = "d MMM yyyy, HH:mm"
            head.append(format.string(from: createdAt))
        }
        return ([head.joined(separator: "\n")] + (body.isEmpty ? [] : [body]))
            .filter { !$0.isEmpty }.joined(separator: "\n\n")
    }

    /// The name a shared file goes out under. The cached copy is named by its
    /// id with no extension, and a receiving app decides what a file is from
    /// its extension, so one is always present: the attachment's own when it
    /// has one, else one derived from its MIME type.
    public static func fileName(for item: JournalAttachmentItem) -> String {
        let base = item.name.replacingOccurrences(of: "/", with: "-")
            .replacingOccurrences(of: ":", with: "-")
            .trimmingCharacters(in: .whitespacesAndNewlines)
        let ext = fileExtension(mime: item.mime)
        let stem = base.isEmpty ? item.id : base
        if !(stem as NSString).pathExtension.isEmpty { return stem }
        return ext.map { stem + "." + $0 } ?? stem
    }

    static func fileExtension(mime: String) -> String? {
        switch mime.lowercased().split(separator: ";").first.map(String.init)?.trimmingCharacters(in: .whitespaces) {
        case "image/jpeg", "image/jpg", "image/pjpeg": return "jpg"
        case "image/png": return "png"
        case "image/heic": return "heic"
        case "image/heif": return "heif"
        case "image/gif": return "gif"
        case "image/webp": return "webp"
        case "image/tiff": return "tiff"
        case "video/quicktime": return "mov"
        case "video/mp4": return "mp4"
        default: return nil
        }
    }
}
