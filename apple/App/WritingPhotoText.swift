import LunaschalCore
import UIKit

/// A picture standing where its `![](photo:…)` marker is in the stored text.
final class WritingPhotoAttachment: NSTextAttachment {
    private static let maxHeight: CGFloat = 420
    private static let cache = NSCache<NSString, UIImage>()

    let photoID: String

    init(photoID: String, store: WritingPhotoStore) {
        self.photoID = photoID
        super.init(data: nil, ofType: nil)
        var picture = Self.cache.object(forKey: photoID as NSString)
        if picture == nil, let data = store.data(photoID), let loaded = UIImage(data: data) {
            Self.cache.setObject(loaded, forKey: photoID as NSString)
            picture = loaded
        }
        // Not downloaded yet: a plain mark, replaced when it arrives.
        image = picture ?? UIImage(systemName: "photo")
    }

    required init?(coder: NSCoder) { nil }

    private func fitted(width: CGFloat) -> CGRect {
        guard let size = image?.size, size.width > 0, size.height > 0 else { return .zero }
        let scale = min(1, max(1, width - 12) / size.width, Self.maxHeight / size.height)
        return CGRect(x: 0, y: 0, width: size.width * scale, height: size.height * scale)
    }

    override func attachmentBounds(for attributes: [NSAttributedString.Key: Any], location: any NSTextLocation,
                                   textContainer: NSTextContainer?, proposedLineFragment: CGRect,
                                   position: CGPoint) -> CGRect {
        fitted(width: proposedLineFragment.width)
    }

    override func attachmentBounds(for textContainer: NSTextContainer?, proposedLineFragment lineFrag: CGRect,
                                   glyphPosition position: CGPoint, characterIndex charIndex: Int) -> CGRect {
        fitted(width: lineFrag.width)
    }
}

/// Between the stored text and what an editor shows.
enum WritingPhotoText {
    static func attributed(_ text: String, attributes: [NSAttributedString.Key: Any],
                           store: WritingPhotoStore) -> NSMutableAttributedString {
        let out = NSMutableAttributedString(string: text, attributes: attributes)
        for photo in WritingPhotos.find(text).reversed() {
            let picture = NSMutableAttributedString(
                attachment: WritingPhotoAttachment(photoID: photo.id, store: store))
            picture.addAttributes(attributes, range: NSRange(location: 0, length: picture.length))
            out.replaceCharacters(in: NSRange(location: photo.location, length: photo.length), with: picture)
        }
        return out
    }

    static func markup(_ shown: NSAttributedString) -> String {
        let out = NSMutableString(string: shown.string)
        var found: [(NSRange, String)] = []
        shown.enumerateAttribute(.attachment, in: NSRange(location: 0, length: shown.length)) { value, range, _ in
            if let picture = value as? WritingPhotoAttachment {
                found.append((range, WritingPhotos.marker(picture.photoID)))
            }
        }
        for (range, marker) in found.reversed() {
            out.replaceCharacters(in: range, with: String(repeating: marker, count: range.length))
        }
        // A placeholder whose picture was lost on the way in stands for nothing.
        return (out as String).replacingOccurrences(of: WritingPhotos.placeholder, with: "")
    }

    /// Small enough to upload and to scroll past; the long side is at most 2048.
    static func jpeg(_ image: UIImage) -> Data? {
        let longest = max(image.size.width, image.size.height) * image.scale
        let scale = min(1, 2048 / max(1, longest))
        let size = CGSize(width: image.size.width * image.scale * scale,
                          height: image.size.height * image.scale * scale)
        let format = UIGraphicsImageRendererFormat()
        format.scale = 1
        return UIGraphicsImageRenderer(size: size, format: format).image { _ in
            image.draw(in: CGRect(origin: .zero, size: size))
        }.jpegData(compressionQuality: 0.85)
    }
}
