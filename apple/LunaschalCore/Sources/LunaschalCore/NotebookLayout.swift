import Foundation
#if canImport(CoreGraphics)
import CoreGraphics
#endif

/// The newspaper as one continuous column: every issue page stacked top to
/// bottom on a single canvas, each at the column's full width and its own
/// height, so reading the paper is one vertical scroll fitted to the width.
public enum NotebookColumn {
    /// Canvas units, the same width a blank notebook page has.
    public static let width: CGFloat = 1240

    /// Each page's place in the column, from each page's height at the
    /// column's width, top to bottom with nothing between them.
    public static func slots(heights: [CGFloat]) -> [CGRect] {
        var y: CGFloat = 0
        return heights.map { height in
            defer { y += height }
            return CGRect(x: 0, y: y, width: width, height: height)
        }
    }

    /// The whole column.
    public static func bounds(of slots: [CGRect]) -> CGRect {
        CGRect(x: 0, y: 0, width: width, height: max(slots.last?.maxY ?? 0, 1))
    }

    /// The page at height `y` in the column, clamped to the first and last.
    public static func slot(atY y: CGFloat, in slots: [CGRect]) -> Int {
        guard !slots.isEmpty else { return 0 }
        return slots.firstIndex { y < $0.maxY } ?? slots.count - 1
    }

    /// What to show for page `slot` in a view of `view` points: the column's
    /// full width from the top of that page, in either orientation. Nothing
    /// is off to either side, so nothing scrolls sideways; the rest of the
    /// paper is below.
    public static func visibleFrame(slot: CGRect, view: CGSize) -> CGRect {
        NotebookFit.width(slot, in: view)
    }

    /// The pages any of `content` lies on, top to bottom: the only ones worth
    /// drawing to find out which carry ink. A newspaper files only those and
    /// its cover, and PaperKit has no way to ask a markup what lies where.
    public static func slots(under content: CGRect, in slots: [CGRect]) -> [Int] {
        guard !content.isNull, !content.isEmpty else { return [] }
        return slots.indices.filter { slots[$0].intersects(content) }
    }
}

/// The half pages of notes hung under a newspaper's pages. A notebook's pages
/// are numbered by position; `sheets` holds the positions that are note
/// sheets, so every other position is an issue page, in order, then any page
/// added after the issue.
public enum NotebookSheets {
    /// A sheet's height as a share of the page it hangs under.
    public static let heightShare: CGFloat = 0.5

    /// The issue page (0-based, in the PDF) at `position`; nil for a sheet or
    /// a page added after the issue.
    public static func pdfIndex(at position: Int, sheets: [Int], pdfPageCount: Int) -> Int? {
        guard position >= 0, !sheets.contains(position) else { return nil }
        let index = position - sheets.filter { $0 < position }.count
        return index < pdfPageCount ? index : nil
    }

    /// The position of the page a sheet hangs under; `position` itself when it
    /// isn't a sheet.
    public static func owner(of position: Int, sheets: [Int]) -> Int {
        var position = position
        while position > 0, sheets.contains(position) { position -= 1 }
        return position
    }

    /// Where a new sheet for `position`'s page goes: after the last it has.
    public static func insertion(under position: Int, sheets: [Int]) -> Int {
        var next = position + 1
        while sheets.contains(next) { next += 1 }
        return next
    }

    /// `sheets` once a sheet is put in at `position`.
    public static func inserting(at position: Int, into sheets: [Int]) -> [Int] {
        (sheets.map { $0 >= position ? $0 + 1 : $0 } + [position]).sorted()
    }

    /// `sheets` once whatever is at `position` is taken out.
    public static func removing(_ position: Int, from sheets: [Int]) -> [Int] {
        sheets.filter { $0 != position }.map { $0 > position ? $0 - 1 : $0 }
    }

    /// What the page at `position` is called: "3" for the issue's third page,
    /// "3 notes" for its first sheet and "3 notes 2" for the next.
    public static func name(at position: Int, sheets: [Int]) -> String {
        let parent = owner(of: position, sheets: sheets)
        let number = "\(parent - sheets.filter { $0 < parent }.count + 1)"
        guard position != parent else { return number }
        let nth = position - parent
        return nth == 1 ? "\(number) notes" : "\(number) notes \(nth)"
    }
}

/// How much of a page to show in a view of a given shape.
public enum NotebookFit {
    /// All of `page`, centred, whatever shape the view is.
    public static func whole(_ page: CGRect, in view: CGSize) -> CGRect {
        guard view.width > 0, view.height > 0, page.width > 0, page.height > 0 else { return page }
        let viewRatio = view.height / view.width
        if page.height / page.width >= viewRatio {
            let width = page.height / viewRatio
            return CGRect(x: page.midX - width / 2, y: page.minY, width: width, height: page.height)
        }
        let height = page.width * viewRatio
        return CGRect(x: page.minX, y: page.midY - height / 2, width: page.width, height: height)
    }

    /// The page's full width, from its top.
    public static func width(_ page: CGRect, in view: CGSize) -> CGRect {
        guard view.width > 0, view.height > 0 else { return page }
        return CGRect(x: page.minX, y: page.minY, width: page.width, height: page.width * view.height / view.width)
    }

    /// How far the canvas may zoom, from the fit up to `maximum` times it.
    /// With zoom off the range is the fit alone, so a palm that lands as a
    /// pinch has nowhere to take the page.
    public static func zoomRange(fitted: CGFloat, maximum: CGFloat, enabled: Bool) -> ClosedRange<CGFloat> {
        enabled ? fitted...(fitted * max(maximum, 1)) : fitted...fitted
    }

    /// Back to the fit's scale from a zoomed-in `visible` frame: the fit's
    /// width and sideways position, centred down the page on wherever the
    /// reader was looking, never above the top.
    public static func unzoomed(_ visible: CGRect, fit: CGRect) -> CGRect {
        CGRect(x: fit.minX, y: max(visible.midY - fit.height / 2, 0), width: fit.width, height: fit.height)
    }
}
