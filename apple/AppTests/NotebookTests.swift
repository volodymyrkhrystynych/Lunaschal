import XCTest
import PDFKit
import PaperKit
import PencilKit
import UIKit
import SwiftUI
import Combine
import LunaschalCore
@testable import Lunaschal

final class NotebookCropTests: XCTestCase {
    private let landscape = CGRect(x: 0, y: 0, width: 1376, height: 1032)

    func testOurWindowOnTheRightKeepsTheLeftHalf() {
        let ours = CGRect(x: 688, y: 0, width: 688, height: 1032)
        XCTAssertEqual(NotebookCrop.otherRegion(screen: landscape, window: ours), CGRect(x: 0, y: 0, width: 688, height: 1032))
    }

    func testOurWindowOnTheLeftKeepsTheRightPart() {
        let ours = CGRect(x: 0, y: 0, width: 458, height: 1032)
        XCTAssertEqual(NotebookCrop.otherRegion(screen: landscape, window: ours), CGRect(x: 458, y: 0, width: 918, height: 1032))
    }

    func testPortraitStackedWindows() {
        let portrait = CGRect(x: 0, y: 0, width: 1032, height: 1376)
        let ours = CGRect(x: 0, y: 0, width: 1032, height: 688)
        XCTAssertEqual(NotebookCrop.otherRegion(screen: portrait, window: ours), CGRect(x: 0, y: 688, width: 1032, height: 688))
    }

    func testStageManagerWindowInTheMiddleTakesTheBiggerSide() {
        let ours = CGRect(x: 300, y: 100, width: 500, height: 800)
        XCTAssertEqual(NotebookCrop.otherRegion(screen: landscape, window: ours), CGRect(x: 800, y: 0, width: 576, height: 1032))
    }

    func testFullScreenHasNoOtherApp() {
        XCTAssertNil(NotebookCrop.otherRegion(screen: landscape, window: landscape))
        // A few points of inset is a border, not another app.
        XCTAssertNil(NotebookCrop.otherRegion(screen: landscape, window: landscape.insetBy(dx: 10, dy: 10)))
    }

    func testPixelRectFollowsTheScreenshotsOwnScale() {
        let region = CGRect(x: 0, y: 0, width: 688, height: 1032)
        XCTAssertEqual(NotebookCrop.pixelRect(region, screen: landscape, imageSize: CGSize(width: 2752, height: 2064)),
                       CGRect(x: 0, y: 0, width: 1376, height: 2064))
        // Not bounds × scale (a downscaled screenshot): still half the image.
        XCTAssertEqual(NotebookCrop.pixelRect(region, screen: landscape, imageSize: CGSize(width: 1000, height: 750)),
                       CGRect(x: 0, y: 0, width: 500, height: 750))
    }

    func testPasteCropsOnlyAScreenSizedImage() throws {
        let ours = CGRect(x: 688, y: 0, width: 688, height: 1032)
        // A system screenshot: exactly the screen at 2x. Lunaschal on the
        // right, so the left half is what's kept.
        let screenshot = try XCTUnwrap(solid(.red, CGSize(width: 2752, height: 2064)))
        XCTAssertTrue(NotebookCrop.isScreenshot(screenshot, screen: landscape, scale: 2))
        let cropped = NotebookCrop.cropIfScreenshot(screenshot, screen: landscape, window: ours, scale: 2)
        XCTAssertEqual(cropped.outcome, .cropped)
        XCTAssertEqual(cropped.image.width, 1376)
        XCTAssertEqual(cropped.image.height, 2064)
        // A copied photo with the screen's shape but not its size goes in whole.
        let photo = try XCTUnwrap(solid(.red, CGSize(width: 1376, height: 1032)))
        XCTAssertFalse(NotebookCrop.isScreenshot(photo, screen: landscape, scale: 2))
        let whole = NotebookCrop.cropIfScreenshot(photo, screen: landscape, window: ours, scale: 2)
        XCTAssertEqual(whole.outcome, .notScreenshot(width: 1376, height: 1032))
        XCTAssertEqual(whole.image.width, 1376)
        // Our window full-screen: a screenshot, but nothing to cut.
        let full = NotebookCrop.cropIfScreenshot(screenshot, screen: landscape, window: landscape, scale: 2)
        XCTAssertEqual(full.outcome, .fullScreen)
        XCTAssertEqual(full.image.width, 2752)
    }

    func testDisplayZoomScreenshotsAreRecognisedByTheNativePixels() throws {
        // "More Space": more points than the panel has pixels at 2x, so only
        // the native size (reported portrait) says what a screenshot is.
        let zoomed = CGRect(x: 0, y: 0, width: 1590, height: 1192)
        let native = CGSize(width: 2064, height: 2752)
        let screenshot = try XCTUnwrap(solid(.red, CGSize(width: 2752, height: 2064)))
        XCTAssertFalse(NotebookCrop.isScreenshot(screenshot, screen: zoomed, scale: 2))
        XCTAssertTrue(NotebookCrop.isScreenshot(screenshot, screen: zoomed, scale: 2, native: native))
        let result = NotebookCrop.cropIfScreenshot(screenshot, screen: zoomed, window: CGRect(x: 795, y: 0, width: 795, height: 1192),
                                                   scale: 2, native: native)
        XCTAssertEqual(result.outcome, .cropped)
        XCTAssertEqual(result.image.width, 1376)
    }

    func testPasteCutsUnlessTheScreenshotClearlyHasLunaschalOnTheOtherSide() throws {
        let screenPixels = CGSize(width: 2752, height: 2064)
        let left = CGRect(x: 0, y: 0, width: 1376, height: 2064), right = CGRect(x: 1376, y: 0, width: 1376, height: 2064)
        // Taken with the reader on the left and Lunaschal on the right.
        let screenshot = try XCTUnwrap(picture(screenPixels) { drawApp($0, left, lines: true); drawApp($0, right, lines: false) })
        let ours = try XCTUnwrap(picture(CGSize(width: 172, height: 258)) { drawApp($0, CGRect(x: 0, y: 0, width: 172, height: 258), lines: false) })
        let onRight = CGRect(x: 688, y: 0, width: 688, height: 1032), onLeft = CGRect(x: 0, y: 0, width: 688, height: 1032)

        XCTAssertFalse(NotebookCrop.sidesSwapped(screenshot, snapshot: ours, screen: landscape, window: onRight))
        let kept = NotebookCrop.cropIfScreenshot(screenshot, screen: landscape, window: onRight, scale: 2, snapshot: ours)
        XCTAssertEqual(kept.outcome, .cropped)
        XCTAssertEqual(kept.image.width, 1376)
        // Lunaschal has since moved to the left: the old screenshot's left
        // half is the reader, so nothing is cut.
        XCTAssertTrue(NotebookCrop.sidesSwapped(screenshot, snapshot: ours, screen: landscape, window: onLeft))
        XCTAssertEqual(NotebookCrop.cropIfScreenshot(screenshot, screen: landscape, window: onLeft, scale: 2, snapshot: ours).outcome,
                       .sidesSwapped)
        // Two blank halves can't be told apart: that's no reason not to cut.
        let blank = try XCTUnwrap(solid(.white, screenPixels))
        let blankOurs = try XCTUnwrap(solid(.white, CGSize(width: 172, height: 258)))
        XCTAssertEqual(NotebookCrop.cropIfScreenshot(blank, screen: landscape, window: onRight, scale: 2, snapshot: blankOurs).outcome,
                       .cropped)
        // A snapshot that resembles neither half (PaperKit's canvas drawn
        // blank, the tool picker missing) doesn't stop the cut either.
        let unlike = try XCTUnwrap(solid(.black, CGSize(width: 172, height: 258)))
        XCTAssertEqual(NotebookCrop.cropIfScreenshot(screenshot, screen: landscape, window: onRight, scale: 2, snapshot: unlike).outcome,
                       .cropped)
    }

    func testCropKeepsTheWholeImageWhenTheShapeDisagrees() throws {
        let image = try XCTUnwrap(solid(.red, CGSize(width: 750, height: 1000)))
        let cropped = NotebookCrop.crop(image, screen: landscape, window: CGRect(x: 688, y: 0, width: 688, height: 1032))
        XCTAssertEqual(cropped.width, 750, "a portrait screenshot of a landscape screen is left whole")
        let wide = try XCTUnwrap(solid(.red, CGSize(width: 1376, height: 1032)))
        XCTAssertEqual(NotebookCrop.crop(wide, screen: landscape, window: CGRect(x: 688, y: 0, width: 688, height: 1032)).width, 688)
    }
}

/// A stand-in app, drawn into `rect` of a picture: a light page with dark
/// bars across it (`lines`), or our notebook (a top bar and a blank page).
private func drawApp(_ context: UIGraphicsImageRendererContext, _ rect: CGRect, lines: Bool) {
    UIColor.white.setFill()
    context.fill(rect)
    UIColor.darkGray.setFill()
    if lines {
        var y = rect.minY + rect.height * 0.08
        while y < rect.maxY - 20 {
            context.fill(CGRect(x: rect.minX + rect.width * 0.08, y: y, width: rect.width * 0.8, height: rect.height * 0.02))
            y += rect.height * 0.06
        }
    } else {
        context.fill(CGRect(x: rect.minX, y: rect.minY, width: rect.width, height: rect.height * 0.08))
        context.fill(CGRect(x: rect.minX + rect.width * 0.1, y: rect.maxY - rect.height * 0.1,
                            width: rect.width * 0.8, height: rect.height * 0.06))
    }
}

private struct NotebookColorHost: UIViewControllerRepresentable {
    let controller: NotebookCanvasController
    func makeUIViewController(context: Context) -> NotebookCanvasController { controller }
    func updateUIViewController(_ controller: NotebookCanvasController, context: Context) {}
}

private func isDark(_ image: CGImage, at point: CGPoint) -> Bool {
    let bytes = CFDataGetBytePtr(image.dataProvider!.data!)!
    let offset = Int(point.y) * image.bytesPerRow + Int(point.x) * 4
    return bytes[offset] < 80 && bytes[offset + 1] < 80 && bytes[offset + 2] < 80
}

func picture(_ size: CGSize, draw: (UIGraphicsImageRendererContext) -> Void) -> CGImage? {
    let format = UIGraphicsImageRendererFormat()
    format.scale = 1
    return UIGraphicsImageRenderer(size: size, format: format).image(actions: draw).cgImage
}

func solid(_ color: UIColor, _ size: CGSize) -> CGImage? {
    let format = UIGraphicsImageRendererFormat()
    format.scale = 1
    return UIGraphicsImageRenderer(size: size, format: format).image { context in
        color.setFill()
        context.fill(CGRect(origin: .zero, size: size))
    }.cgImage
}

/// An issue made while new issues were columns, as that build saved it:
/// those stay columns, since ink can't be cut out of one by region.
@MainActor
func columnIssue(_ store: NotebookStore, pdf: URL, pageCount: Int) throws -> Notebook {
    var paper = try store.createNewspaper(date: "2026-10-06", pdf: pdf, pageCount: pageCount)
    paper.layout = .column
    try JSONEncoder().encode(paper).write(to: store.root.appendingPathComponent(paper.id + ".json"))
    return try store.notebook(paper.id)
}

@MainActor
final class NotebookEditorTests: XCTestCase {
    func testWhitePaperKeepsLightInkTraitsInsideDarkSwiftUI() async throws {
        let store = try store()
        let controller = NotebookCanvasController(model: NotebookEditorModel(store: store, notebook: try store.create()))
        let host = UIHostingController(rootView: NotebookColorHost(controller: controller).environment(\.colorScheme, .dark))
        let window = UIWindow(frame: CGRect(x: 0, y: 0, width: 1024, height: 1366))
        window.overrideUserInterfaceStyle = .dark
        window.rootViewController = host
        window.makeKeyAndVisible()
        defer { window.isHidden = true }
        for scheme in [ColorScheme.dark, .light, .dark] {
            host.rootView = NotebookColorHost(controller: controller).environment(\.colorScheme, scheme)
            host.view.layoutIfNeeded()
            try await Task.sleep(for: .milliseconds(100))
            XCTAssertEqual(controller.paper.traitCollection.userInterfaceStyle, .light)
            XCTAssertEqual(controller.paper.view.traitCollection.userInterfaceStyle, .light)
            for white in [false, true] {
                let component = white ? 1.0 : 0.0
                controller.drawingToolbar.select(DrawingFavorite(kind: "pen", red: component, green: component, blue: component, width: 12))
                let tool = try XCTUnwrap(controller.paper.drawingTool as? PKInkingTool)
                let points = [20.0, 50.0, 80.0].enumerated().map { index, x in
                    PKStrokePoint(location: CGPoint(x: x, y: 50), timeOffset: Double(index) * 0.1,
                                  size: CGSize(width: 12, height: 12), opacity: 1, force: 1, azimuth: 0, altitude: .pi / 2)
                }
                let drawing = PKDrawing(strokes: [PKStroke(ink: tool.ink, path: PKStrokePath(controlPoints: points, creationDate: Date()))])
                var rendered: CGImage?
                controller.paper.view.traitCollection.performAsCurrent {
                    rendered = drawing.image(from: CGRect(x: 0, y: 0, width: 100, height: 100), scale: 1).cgImage
                }
                XCTAssertEqual(isDark(try XCTUnwrap(rendered), at: CGPoint(x: 50, y: 50)), !white,
                               "The rendered stroke must match the selected black/white swatch in \(scheme)")
            }
        }
    }

    func testInitialToolMatchesTheFavoriteWithoutAToolChange() throws {
        let store = try store()
        let controller = NotebookCanvasController(model: NotebookEditorModel(store: store, notebook: try store.create()))
        controller.loadViewIfNeeded()
        let chosen = try XCTUnwrap(controller.drawingToolbar.preferences.favorites.first?.tool as? PKInkingTool)
        let active = try XCTUnwrap(controller.paper.drawingTool as? PKInkingTool)
        XCTAssertEqual(active.inkType, chosen.inkType)
        XCTAssertEqual(active.color, chosen.color)
        XCTAssertEqual(active.width, chosen.width)
        XCTAssertEqual(controller.overrideUserInterfaceStyle, .light)
    }

    func testCompactToolbarOwnsPencilInteractionAndAppliesSizeToCanvas() throws {
        let store = try store()
        let controller = NotebookCanvasController(model: NotebookEditorModel(store: store, notebook: try store.create()))
        controller.loadViewIfNeeded()
        let interaction = try XCTUnwrap(controller.view.interactions.compactMap { $0 as? UIPencilInteraction }.first)
        XCTAssertTrue(interaction.delegate === controller.drawingToolbar)
        XCTAssertTrue(interaction.isEnabled)
        var pen = DrawingFavorite(kind: "pen", blue: 0.7)
        controller.drawingToolbar.select(pen)
        pen.width = pen.widthPresets[3]
        controller.drawingToolbar.updateActiveTool(pen)
        XCTAssertEqual((controller.paper.drawingTool as? PKInkingTool)?.width, CGFloat(pen.width))
        controller.drawingToolbar.performPencilAction(.switchEraser)
        XCTAssertNotNil(controller.paper.drawingTool as? PKEraserTool)
        controller.drawingToolbar.performPencilAction(.switchEraser)
        XCTAssertEqual(controller.paper.drawingTool as? PKInkingTool, pen.tool as? PKInkingTool)
    }

    private func store() throws -> NotebookStore {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        addTeardownBlock { try? FileManager.default.removeItem(at: root) }
        return try NotebookStore(root: root)
    }

    private func issuePDF(pages: Int) throws -> URL {
        let url = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString + ".pdf")
        // Landscape-ish tabloid pages, so the page shape is visibly not A4.
        let data = UIGraphicsPDFRenderer(bounds: CGRect(x: 0, y: 0, width: 800, height: 1000)).pdfData { context in
            for index in 0..<pages {
                context.beginPage()
                UIColor.black.setFill()
                context.fill(CGRect(x: 0, y: 900, width: 800, height: 100))
                ("Page \(index + 1)" as NSString).draw(at: CGPoint(x: 40, y: 40), withAttributes: [.font: UIFont.systemFont(ofSize: 40)])
            }
        }
        try data.write(to: url)
        return url
    }

    /// RGBA of one pixel, top-left origin.
    private func pixel(_ image: CGImage, x: Int, y: Int) -> (r: UInt8, g: UInt8, b: UInt8) {
        var bytes = [UInt8](repeating: 0, count: 4)
        let context = CGContext(data: &bytes, width: 1, height: 1, bitsPerComponent: 8, bytesPerRow: 4,
                                space: CGColorSpace(name: CGColorSpace.sRGB)!,
                                bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
        context.draw(image, in: CGRect(x: -x, y: y - image.height + 1, width: image.width, height: image.height))
        return (bytes[0], bytes[1], bytes[2])
    }

    func testPagesAddDeleteAndBounds() throws {
        let store = try store()
        let model = NotebookEditorModel(store: store, notebook: try store.create())
        XCTAssertEqual(model.pageCount, 1)
        XCTAssertFalse(model.canDeleteCurrent, "the last page stays")
        model.addPage()
        model.addPage()
        XCTAssertEqual(model.pageCount, 3)
        XCTAssertEqual(model.current, 2)
        model.go(to: 7)
        XCTAssertEqual(model.current, 2)
        model.go(to: 1)
        model.deleteCurrentPage()
        XCTAssertEqual(model.pageCount, 2)
        XCTAssertEqual(model.current, 1)
        XCTAssertEqual(model.pageLabel, "2 / 2")
    }

    func testScreenshotLandsOnTheCurrentPageAndRoundTrips() async throws {
        let store = try store()
        let notebook = try store.create()
        let model = NotebookEditorModel(store: store, notebook: notebook)
        model.addPage()
        model.insertScreenshot(try XCTUnwrap(solid(.red, CGSize(width: 600, height: 400))))
        XCTAssertTrue(NotebookPage.isBlank(model.pages[0]))
        XCTAssertFalse(NotebookPage.isBlank(model.pages[1]))
        XCTAssertEqual(model.marked, [1])
        // Below what's there, the second time.
        let first = model.pages[1].contentsRenderFrame
        model.insertScreenshot(try XCTUnwrap(solid(.blue, CGSize(width: 600, height: 400))))
        XCTAssertGreaterThan(model.pages[1].contentsRenderFrame.maxY, first.maxY)
        await model.checkpoint()

        let saved = try store.notebook(notebook.id)
        XCTAssertEqual(saved.pageCount, 2)
        XCTAssertEqual(saved.markedPages, [1])
        XCTAssertNotNil(try store.previewURL(saved))
        let reopened = NotebookEditorModel(store: store, notebook: saved)
        XCTAssertEqual(reopened.pageCount, 2)
        XCTAssertFalse(NotebookPage.isBlank(reopened.pages[1]))
    }

    /// The file's identity on disk: a linked file shares it with its source.
    private func inode(_ store: NotebookStore, _ notebook: Notebook, _ name: String) throws -> Int {
        let url = try XCTUnwrap(store.previewURL(notebook)).deletingLastPathComponent().appendingPathComponent(name)
        return try XCTUnwrap(FileManager.default.attributesOfItem(atPath: url.path)[.systemFileNumber] as? Int)
    }

    func testAnAutosaveWritesOnlyTheTouchedPageAndKeepsThePreview() async throws {
        let store = try store()
        let model = NotebookEditorModel(store: store, notebook: try store.create())
        model.addPage()
        model.addPage()
        model.insertScreenshot(try XCTUnwrap(solid(.red, CGSize(width: 600, height: 400))))
        await model.checkpoint()
        let first = try store.notebook(model.notebook.id)
        let before = try ["page-0.markup", "page-1.markup", "page-2.markup", "preview.png"].map { try inode(store, first, $0) }

        model.go(to: 1)
        model.insertScreenshot(try XCTUnwrap(solid(.blue, CGSize(width: 600, height: 400))))
        await model.checkpoint(final: false)
        let second = try store.notebook(model.notebook.id)
        XCTAssertNotEqual(second.checkpoint, first.checkpoint)
        XCTAssertEqual(try inode(store, second, "page-0.markup"), before[0], "untouched pages are linked, not rewritten")
        XCTAssertNotEqual(try inode(store, second, "page-1.markup"), before[1], "the touched page is written")
        XCTAssertEqual(try inode(store, second, "page-2.markup"), before[2])
        XCTAssertEqual(try inode(store, second, "preview.png"), before[3], "the cover wasn't touched")
        XCTAssertEqual(second.markedPages, [1, 2])
        let reopened = NotebookEditorModel(store: store, notebook: second)
        XCTAssertEqual(reopened.pages.map(NotebookPage.isBlank), [true, false, false])
    }

    func testOnlyLeavingRedrawsATouchedCover() async throws {
        let store = try store()
        let model = NotebookEditorModel(store: store, notebook: try store.create())
        await model.checkpoint()
        let blank = try Data(contentsOf: XCTUnwrap(store.previewURL(store.notebook(model.notebook.id))))
        model.insertScreenshot(try XCTUnwrap(solid(.red, CGSize(width: 600, height: 400))))
        await model.checkpoint(final: false)
        let autosaved = try store.notebook(model.notebook.id)
        XCTAssertEqual(try Data(contentsOf: XCTUnwrap(store.previewURL(autosaved))), blank)
        XCTAssertFalse(NotebookPage.isBlank(NotebookEditorModel(store: store, notebook: autosaved).pages[0]),
                       "the ink is saved even though the preview waits")
        // Nothing new to write, but the preview is behind: Back catches it up.
        await model.checkpoint()
        let left = try store.notebook(model.notebook.id)
        XCTAssertNotEqual(left.checkpoint, autosaved.checkpoint)
        XCTAssertNotEqual(try Data(contentsOf: XCTUnwrap(store.previewURL(left))), blank)
        // And with nothing behind at all, Back writes nothing.
        await model.checkpoint()
        XCTAssertEqual(try store.notebook(model.notebook.id).checkpoint, left.checkpoint)
    }

    func testDeletingAPageKeepsEveryOtherPageItsOwnInk() async throws {
        let store = try store()
        let model = NotebookEditorModel(store: store, notebook: try store.create())
        model.addPage()
        model.insertScreenshot(try XCTUnwrap(solid(.red, CGSize(width: 600, height: 400))))
        model.addPage()
        model.addPage()
        model.insertScreenshot(try XCTUnwrap(solid(.blue, CGSize(width: 600, height: 300))))
        await model.checkpoint()
        let frames = model.pages.map(\.contentsRenderFrame)
        // Page 3 goes; pages 1, 2 and 4 are linked from where they were.
        model.go(to: 2)
        model.deleteCurrentPage()
        await model.checkpoint(final: false)
        let reopened = NotebookEditorModel(store: store, notebook: try store.notebook(model.notebook.id))
        XCTAssertEqual(reopened.pages.map(\.contentsRenderFrame), [frames[0], frames[1], frames[3]])
    }

    func testReopeningANotebookStillSavingPicksUpItsEditor() async throws {
        let store = try store()
        let notebook = try store.create()
        let first = NotebookEditorModel.open(store: store, notebook: notebook)
        first.addPage()
        // Back: the save hasn't landed, and the notebook is opened again.
        let reopened = NotebookEditorModel.open(store: store, notebook: notebook)
        XCTAssertTrue(reopened === first)
        XCTAssertEqual(reopened.pageCount, 2)
        XCTAssertFalse(NotebookEditorModel.open(store: store, notebook: try store.create()) === first,
                       "another notebook gets its own editor")
        await reopened.checkpoint()
        XCTAssertEqual(try store.notebook(notebook.id).pageCount, 2)
    }

    func testRestoreWaitsForASaveUnderWay() async throws {
        let store = try store()
        let model = NotebookEditorModel(store: store, notebook: try store.create())
        await model.checkpoint()
        model.insertScreenshot(try XCTUnwrap(solid(.red, CGSize(width: 600, height: 400))))
        await model.checkpoint()
        let red = model.pages[0].contentsRenderFrame
        model.insertScreenshot(try XCTUnwrap(solid(.blue, CGSize(width: 600, height: 400))))
        let saving = Task { await model.checkpoint() }
        await Task.yield()
        // The save under way lands first; the restore then goes back from it.
        await model.restorePrevious()
        await saving.value
        XCTAssertNil(model.error)
        XCTAssertEqual(model.pages[0].contentsRenderFrame, red)
        XCTAssertEqual(NotebookEditorModel(store: store, notebook: try store.notebook(model.notebook.id))
            .pages[0].contentsRenderFrame, red)
    }

    func testBackOnAnUntouchedNotebookStillLeavesOneToContinue() async throws {
        let store = try store()
        let notebook = try store.create()
        await NotebookEditorModel(store: store, notebook: notebook).checkpoint()
        XCTAssertNotNil(try store.notebook(notebook.id).checkpoint)
    }

    func testRenderIsUprightAndSkipsBlankPages() async throws {
        let store = try store()
        let model = NotebookEditorModel(store: store, notebook: try store.create())
        model.addPage()
        model.insertScreenshot(try XCTUnwrap(solid(.red, CGSize(width: 1000, height: 300))))
        let files = await model.renderForSave()
        XCTAssertEqual(files.map(\.name), ["Notes p2.jpg"])
        // The picture went in at the top of the page; it must render at the top.
        let image = try XCTUnwrap(UIImage(data: files[0].data)?.cgImage)
        let top = pixel(image, x: image.width / 2, y: 80)
        let bottom = pixel(image, x: image.width / 2, y: image.height - 80)
        XCTAssertGreaterThan(top.r, 200); XCTAssertLessThan(top.g, 80)
        XCTAssertGreaterThan(bottom.g, 200, "the bottom of the page stays white")
    }

    func testNewspaperPagesKeepTheirShapeAndFileTheCoverPlusMarked() async throws {
        let store = try store()
        let notebook = try store.createNewspaper(date: "2026-10-06", pdf: try issuePDF(pages: 4), pageCount: 4)
        let model = NotebookEditorModel(store: store, notebook: notebook)
        XCTAssertNil(model.error)
        // One scroll of four pages, each its own markup at the column's width
        // in its own shape, stacked top to bottom.
        XCTAssertTrue(model.isStack)
        XCTAssertEqual(model.pageCount, 4)
        XCTAssertEqual(model.pages.count, 4)
        XCTAssertEqual(model.pages[0].bounds.size, CGSize(width: 1240, height: 1550))
        XCTAssertEqual(model.slots[3], CGRect(x: 0, y: 1550 * 3, width: 1240, height: 1550))
        XCTAssertEqual(model.pageLabel, "p. 1 / 4")
        XCTAssertFalse(model.canDeleteCurrent, "issue pages can't be deleted")
        model.go(to: 2)
        model.insertScreenshot(try XCTUnwrap(solid(.red, CGSize(width: 400, height: 300))))
        model.addPage()
        XCTAssertEqual(model.pageCount, 5)
        XCTAssertTrue(model.canDeleteCurrent, "a page added after the issue can go again")
        XCTAssertEqual(model.slots[4], CGRect(x: 0, y: 1550 * 4, width: 1240, height: NotebookPage.blank.height))

        let files = await model.renderForSave()
        XCTAssertEqual(files.map(\.name), ["Toronto Star 2026-10-06 p1.jpg", "Toronto Star 2026-10-06 p3.jpg"])
        XCTAssertEqual(model.entryText, "Toronto Star, 2026-10-06")
        // The newspaper is drawn under the ink: the black band at the page's foot.
        let cover = try XCTUnwrap(UIImage(data: files[0].data)?.cgImage)
        XCTAssertLessThan(pixel(cover, x: cover.width / 2, y: cover.height - 20).r, 60)
        XCTAssertGreaterThan(pixel(cover, x: cover.width / 2, y: cover.height / 2).r, 200)
    }

    func testLockedPicturesLeaveTheCanvasButStayOnThePage() async throws {
        let store = try store()
        let notebook = try store.create()
        let model = NotebookEditorModel(store: store, notebook: notebook)
        XCTAssertFalse(model.currentHasPictures)
        model.insertScreenshot(try XCTUnwrap(solid(.red, CGSize(width: 1000, height: 300))))
        XCTAssertTrue(model.currentHasPictures)
        let frame = model.pages[0].contentsRenderFrame

        await model.lockPictures()
        XCTAssertTrue(model.currentIsLocked)
        XCTAssertFalse(model.currentHasPictures)
        XCTAssertTrue(NotebookPage.isBlank(model.pages[0]), "nothing left on the canvas to drag")
        XCTAssertEqual(model.lockedLayer(0)?.contentsRenderFrame, frame)
        // Still drawn, and still filed.
        let files = await model.renderForSave()
        XCTAssertEqual(files.count, 1)
        let image = try XCTUnwrap(UIImage(data: files[0].data)?.cgImage)
        XCTAssertGreaterThan(pixel(image, x: image.width / 2, y: 80).r, 200)
        // A new picture goes below the locked one, and can be locked with it.
        model.insertScreenshot(try XCTUnwrap(solid(.blue, CGSize(width: 1000, height: 300))))
        XCTAssertGreaterThan(model.pages[0].contentsRenderFrame.minY, frame.maxY)
        await model.lockPictures()
        XCTAssertGreaterThan(try XCTUnwrap(model.lockedLayer(0)).contentsRenderFrame.maxY, frame.maxY + 300)

        // Survives a reopen.
        await model.checkpoint()
        let reopened = NotebookEditorModel(store: store, notebook: try store.notebook(notebook.id))
        XCTAssertTrue(reopened.currentIsLocked)
        XCTAssertTrue(NotebookPage.isBlank(reopened.pages[0]))

        await reopened.unlockPictures()
        XCTAssertFalse(reopened.currentIsLocked)
        XCTAssertTrue(reopened.currentHasPictures)
        XCTAssertFalse(NotebookPage.isBlank(reopened.pages[0]))
        await reopened.checkpoint()
        XCTAssertEqual(try store.lockedLayers(store.notebook(notebook.id)), [nil])
    }

    func testLockAndUnlockCanBeRepeatedWithoutLosingAnything() async throws {
        let store = try store()
        let notebook = try store.create()
        var model = NotebookEditorModel(store: store, notebook: notebook)
        model.insertScreenshot(try XCTUnwrap(solid(.red, CGSize(width: 1000, height: 300))))
        let frame = model.pages[0].contentsRenderFrame
        for _ in 0..<3 {
            await model.lockPictures()
            XCTAssertTrue(model.currentIsLocked)
            await model.checkpoint()
            model = NotebookEditorModel(store: store, notebook: try store.notebook(notebook.id))
            await model.unlockPictures()
            XCTAssertFalse(model.currentIsLocked)
            XCTAssertEqual(model.pages[0].contentsRenderFrame, frame)
            await model.checkpoint()
            model = NotebookEditorModel(store: store, notebook: try store.notebook(notebook.id))
            XCTAssertEqual(model.pages[0].contentsRenderFrame, frame, "the pictures survive a reload")
        }
    }

    func testLockingKeepsInkAndLocksPerPage() async throws {
        let store = try store()
        let model = NotebookEditorModel(store: store, notebook: try store.create())
        model.insertScreenshot(try XCTUnwrap(solid(.red, CGSize(width: 600, height: 300))))
        model.addPage()
        model.insertScreenshot(try XCTUnwrap(solid(.red, CGSize(width: 600, height: 300))))
        model.go(to: 0)
        await model.lockPictures()
        XCTAssertTrue(model.currentIsLocked)
        model.go(to: 1)
        XCTAssertFalse(model.currentIsLocked, "only the page it was locked on")
        XCTAssertTrue(model.currentHasPictures)
        model.deleteCurrentPage()
        XCTAssertEqual(model.locked.count, 1)
        XCTAssertTrue(model.currentIsLocked)
    }

    func testInboxScreenshotsArePlacedWhenAnEditorOpens() throws {
        let store = try store()
        let png = try XCTUnwrap(UIImage(cgImage: XCTUnwrap(solid(.green, CGSize(width: 300, height: 200)))).pngData())
        try store.enqueueScreenshot(png)
        let model = NotebookEditorModel(store: store, notebook: try store.create())
        model.drainInbox()
        XCTAssertFalse(NotebookPage.isBlank(model.pages[0]))
        XCTAssertEqual(store.inboxCount(), 0)
    }

    func testScreenshotWithNoEditorWaitsInTheInbox() throws {
        let store = try store()
        let session = NotebookSession.shared
        let (savedStore, savedEditor) = (session.store, session.editor)
        defer { session.store = savedStore; session.editor = savedEditor }
        session.store = store
        session.editor = nil
        let png = try XCTUnwrap(UIImage(cgImage: XCTUnwrap(solid(.green, CGSize(width: 300, height: 200)))).pngData())
        XCTAssertEqual(try session.deliver(png), "Saved for the next notebook you open.")
        XCTAssertEqual(store.inboxCount(), 1)
        let model = NotebookEditorModel(store: store, notebook: try store.create())
        session.editor = model
        XCTAssertEqual(try session.deliver(png), "Added to page 1.")
        XCTAssertThrowsError(try session.deliver(Data("not an image".utf8)))
    }

    // MARK: Ink the canvas hasn't reported yet

    /// A canvas over `model`, loaded, with its delegate as the editor wires it.
    private func canvas(_ model: NotebookEditorModel) -> NotebookCanvasController {
        let controller = NotebookCanvasController(model: model)
        model.canvas = controller
        controller.loadViewIfNeeded()
        return controller
    }

    /// Puts `markup` on the canvas the way a stroke does before PaperKit has
    /// told its delegate: the model has not seen it.
    private func drawUnreported(_ markup: PaperMarkup, on controller: NotebookCanvasController) {
        let delegate = controller.paper.delegate
        controller.paper.delegate = nil
        controller.paper.markup = markup
        controller.paper.delegate = delegate
    }

    private func inked(_ page: PaperMarkup) throws -> PaperMarkup {
        var markup = page
        markup.insertNewImage(try XCTUnwrap(solid(.red, CGSize(width: 300, height: 200))),
                              frame: CGRect(x: 60, y: 60, width: 300, height: 200))
        return markup
    }

    private func scrollViews(_ root: UIView) -> [UIScrollView] {
        ([root as? UIScrollView].compactMap { $0 }) + root.subviews.flatMap(scrollViews)
    }

    /// In a window, laid out, as the editor shows it.
    private func shown(_ model: NotebookEditorModel) -> NotebookCanvasController {
        let controller = canvas(model)
        let window = UIWindow(frame: CGRect(x: 0, y: 0, width: 1024, height: 1366))
        window.rootViewController = controller
        window.makeKeyAndVisible()
        controller.view.layoutIfNeeded()
        addTeardownBlock { window.isHidden = true }
        return controller
    }

    func testOneFingerDoesNotScrollANotesPage() throws {
        let store = try store()
        let controller = shown(NotebookEditorModel(store: store, notebook: try store.create()))
        let scrolls = scrollViews(controller.paper.view)
        XCTAssertFalse(scrolls.isEmpty, "PaperKit scrolls with a UIScrollView")
        // A palm slipping past palm rejection used to slide the page; two fingers still pinch and pan.
        XCTAssertTrue(scrolls.allSatisfy { $0.panGestureRecognizer.minimumNumberOfTouches == 2 })
    }

    /// Every page's canvas holds still under one finger, not only the first:
    /// after a page is added, after turning back, and after a paste reloads
    /// the page, which PaperKit answers by laying its views out again.
    func testOneFingerScrollsNoNotesPageAfterTurnsAndPastes() throws {
        let store = try store()
        let model = NotebookEditorModel(store: store, notebook: try store.create())
        let controller = shown(model)
        func check(_ when: String) {
            controller.view.setNeedsLayout()
            controller.view.layoutIfNeeded()
            for canvas in controller.papers.values where !canvas.view.isHidden {
                let scrolls = scrollViews(canvas.view)
                XCTAssertFalse(scrolls.isEmpty, when)
                for scroll in scrolls {
                    XCTAssertEqual(scroll.panGestureRecognizer.minimumNumberOfTouches, 2, "one finger scrolls \(when)")
                    XCTAssertFalse(scroll.alwaysBounceHorizontal, "bounces sideways \(when)")
                    XCTAssertFalse(scroll.alwaysBounceVertical, "bounces down \(when)")
                    XCTAssertLessThanOrEqual(scroll.contentSize.width, scroll.bounds.width + 1, "room to scroll sideways \(when)")
                }
            }
        }
        check("on the first page")
        model.addPage()
        controller.show(page: model.current, revision: model.revision)
        check("on an added page")
        model.go(to: 0)
        controller.show(page: model.current, revision: model.revision)
        check("after turning back")
        model.insertScreenshot(try XCTUnwrap(solid(.red, CGSize(width: 300, height: 200))))
        controller.show(page: model.current, revision: model.revision)
        check("after a paste")
        // PaperKit setting its scroll views up again, as it seems to on the
        // iPad: the next layout takes one-finger scrolling away again.
        for scroll in scrollViews(controller.paper.view) {
            scroll.panGestureRecognizer.minimumNumberOfTouches = 1
            scroll.alwaysBounceVertical = true
        }
        check("after PaperKit reset its scroll views")
    }

    /// A newspaper's stack scrolls down, never sideways, until zoomed in.
    func testTheNewspaperStackDoesNotScrollSidewaysUnzoomed() throws {
        let store = try store()
        let notebook = try store.createNewspaper(date: "2026-10-06", pdf: try issuePDF(pages: 3), pageCount: 3)
        let model = NotebookEditorModel(store: store, notebook: notebook)
        let controller = shown(model)
        let stack = try XCTUnwrap(scrollViews(controller.view).first { $0.accessibilityIdentifier == "notebook-stack" })
        controller.view.layoutIfNeeded()
        XCTAssertLessThanOrEqual(stack.contentSize.width, stack.bounds.width, "nothing off to either side")
        XCTAssertFalse(stack.alwaysBounceHorizontal)
        stack.contentOffset = CGPoint(x: 40, y: 0)
        controller.view.layoutIfNeeded()
        XCTAssertEqual(stack.contentOffset.x, 0, accuracy: 0.5, "a sideways drag has nowhere to go")
        controller.scroll(toSlot: 2, animated: false)
        var inner = controller.papers.values.flatMap { scrollViews($0.view) }
        XCTAssertTrue(inner.allSatisfy { !$0.isScrollEnabled }, "no page's own canvas scrolls after scrolling the stack")
        // Switched back on behind our back: the next layout turns it off again.
        inner.forEach { $0.isScrollEnabled = true }
        controller.view.setNeedsLayout()
        controller.view.layoutIfNeeded()
        inner = controller.papers.values.flatMap { scrollViews($0.view) }
        XCTAssertTrue(inner.allSatisfy { !$0.isScrollEnabled }, "and stays off after PaperKit resets it")
    }

    func testToolChangeAfterInsertingPhotoReturnsFirstResponderToCanvas() throws {
        let store = try store()
        let model = NotebookEditorModel(store: store, notebook: try store.create())
        let controller = shown(model)
        model.insertScreenshot(try XCTUnwrap(solid(.red, CGSize(width: 300, height: 200))))
        controller.show(page: model.current, revision: model.revision)
        let selectionEditor = UITextField(frame: CGRect(x: 0, y: 0, width: 100, height: 30))
        controller.view.addSubview(selectionEditor)
        selectionEditor.becomeFirstResponder()
        XCTAssertTrue(selectionEditor.isFirstResponder)
        controller.drawingToolbar.select(DrawingFavorite(kind: "marker", red: 1, width: 12))
        XCTAssertTrue(controller.paper.isFirstResponder)
        XCTAssertFalse(selectionEditor.isFirstResponder)
        XCTAssertFalse(NotebookPage.isBlank(try XCTUnwrap(controller.paper.markup)))
    }

    func testTheNewspaperColumnStillScrollsWithOneFinger() throws {
        let store = try store()
        let notebook = try columnIssue(store, pdf: try issuePDF(pages: 2), pageCount: 2)
        let controller = shown(NotebookEditorModel(store: store, notebook: notebook))
        let scrolls = scrollViews(controller.paper.view)
        XCTAssertFalse(scrolls.isEmpty)
        XCTAssertTrue(scrolls.contains { $0.panGestureRecognizer.minimumNumberOfTouches == 1 })
    }

    /// A newspaper is read by scrolling the stack with one finger; its pages'
    /// own canvases hold still under it.
    func testANewspaperScrollsAsOneStackWithOneFinger() throws {
        let store = try store()
        let notebook = try store.createNewspaper(date: "2026-10-06", pdf: try issuePDF(pages: 2), pageCount: 2)
        let controller = shown(NotebookEditorModel(store: store, notebook: notebook))
        let stack = try XCTUnwrap(scrollViews(controller.view).first { $0.accessibilityIdentifier == "notebook-stack" })
        XCTAssertTrue(stack.isScrollEnabled)
        XCTAssertEqual(stack.panGestureRecognizer.minimumNumberOfTouches, 1)
        XCTAssertGreaterThan(stack.contentSize.height, stack.bounds.height, "two pages are taller than the window")
        let inner = controller.papers.values.flatMap { scrollViews($0.view) }
        XCTAssertFalse(inner.isEmpty)
        XCTAssertTrue(inner.allSatisfy { !$0.isScrollEnabled }, "a page's own canvas never scrolls")
    }

    /// Only the pages near the screen have canvases, so a sixty-page issue
    /// isn't sixty canvases; a page written on keeps its canvas, so nothing it
    /// holds can go with it.
    func testOnlyPagesNearTheScreenHaveCanvasesUnlessWrittenOn() throws {
        let store = try store()
        let notebook = try store.createNewspaper(date: "2026-10-06", pdf: try issuePDF(pages: 8), pageCount: 8)
        let model = NotebookEditorModel(store: store, notebook: notebook)
        let controller = shown(model)
        func pagesWithCanvases() -> Set<Int> { Set(controller.papers.keys.compactMap { model.pageKeys.firstIndex(of: $0) }) }
        XCTAssertEqual(pagesWithCanvases(), [0, 1])
        let first = try XCTUnwrap(controller.papers[model.pageKeys[0]])
        first.markup = try inked(model.pages[0])
        XCTAssertFalse(NotebookPage.isBlank(model.pages[0]))

        controller.scroll(toSlot: 6, animated: false)
        XCTAssertEqual(model.current, 6)
        XCTAssertEqual(pagesWithCanvases(), [0, 5, 6, 7], "page 1 kept; page 2 let go")
        XCTAssertTrue(controller.papers[model.pageKeys[0]] === first)
        XCTAssertEqual(first.markup, model.pages[0], "the written page's canvas still holds its ink")
    }

    /// The point of the stack: an autosave encodes the page written on, not
    /// the whole issue.
    func testAStackAutosaveWritesOnlyThePageWrittenOn() async throws {
        let store = try store()
        let notebook = try store.createNewspaper(date: "2026-10-06", pdf: try issuePDF(pages: 8), pageCount: 8)
        let model = NotebookEditorModel(store: store, notebook: notebook)
        await model.checkpoint()
        model.canvasChanged(try inked(model.pages[5]), page: 5)
        await model.checkpoint(final: false)
        XCTAssertTrue(model.log.lines.last?.contains("autosave: wrote p6 ·") == true, model.log.text)
        await model.checkpoint()
        XCTAssertEqual(try store.notebook(notebook.id).markedPages, [5])
    }

    func testAddingAPageKeepsInkTheCanvasHadNotReported() async throws {
        let store = try store()
        let notebook = try store.create()
        let model = NotebookEditorModel(store: store, notebook: notebook)
        let controller = canvas(model)
        drawUnreported(try inked(model.pages[0]), on: controller)
        XCTAssertTrue(NotebookPage.isBlank(model.pages[0]), "the model has not been told")

        model.addPage()
        XCTAssertFalse(NotebookPage.isBlank(model.pages[0]), "the first page keeps what was drawn")
        XCTAssertTrue(NotebookPage.isBlank(model.pages[1]))
        XCTAssertEqual(model.current, 1)
        // SwiftUI then shows the new page; the canvas is blank, and the ink is what Save files.
        controller.show(page: model.current, revision: model.revision)
        XCTAssertTrue(NotebookPage.isBlank(try XCTUnwrap(controller.paper.markup)))
        let files = await model.renderForSave()
        XCTAssertEqual(files.map(\.name), ["Notes p1.jpg"])
        await model.checkpoint()
        let reopened = NotebookEditorModel(store: store, notebook: try store.notebook(notebook.id))
        XCTAssertFalse(NotebookPage.isBlank(reopened.pages[0]))
    }

    func testTurningThePageKeepsInkTheCanvasHadNotReported() throws {
        let store = try store()
        let model = NotebookEditorModel(store: store, notebook: try store.create())
        model.addPage()
        let controller = canvas(model)
        drawUnreported(try inked(model.pages[1]), on: controller)
        model.go(to: 0)
        XCTAssertFalse(NotebookPage.isBlank(model.pages[1]))
        XCTAssertTrue(NotebookPage.isBlank(model.pages[0]))
        XCTAssertEqual(model.marked, [1])
    }

    func testSavingKeepsInkTheCanvasHadNotReported() async throws {
        let store = try store()
        let notebook = try store.create()
        let model = NotebookEditorModel(store: store, notebook: notebook)
        // Held, as the editor holds it: the model's reference is weak.
        let controller = canvas(model)
        drawUnreported(try inked(model.pages[0]), on: controller)
        let files = await model.renderForSave()
        XCTAssertEqual(files.map(\.name), ["Notes p1.jpg"])
        await model.checkpoint()
        XCTAssertEqual(try store.notebook(notebook.id).markedPages, [0])
        withExtendedLifetime(controller) {}
    }

    /// Written page by page, turning away from each: Save files every one,
    /// not only the page on screen.
    func testSaveFilesEveryWrittenPageNotOnlyTheOneShown() async throws {
        let store = try store()
        let model = NotebookEditorModel(store: store, notebook: try store.create())
        let controller = canvas(model)
        controller.show(page: model.current, revision: model.revision)
        for page in 0..<3 {
            if page > 0 {
                model.addPage()
                controller.show(page: model.current, revision: model.revision)
            }
            drawUnreported(try inked(model.pages[page]), on: controller)
        }
        model.go(to: 1)
        controller.show(page: model.current, revision: model.revision)
        await model.checkpoint()
        let files = await model.renderForSave()
        XCTAssertEqual(files.map(\.name), ["Notes p1.jpg", "Notes p2.jpg", "Notes p3.jpg"])
        withExtendedLifetime(controller) {}
    }

    // MARK: A canvas per notes page

    /// A picture on a page, in its own place so two pages' ink differs.
    private func marked(_ page: PaperMarkup, at y: CGFloat) throws -> PaperMarkup {
        var markup = page
        markup.insertNewImage(try XCTUnwrap(solid(.blue, CGSize(width: 200, height: 100))),
                              frame: CGRect(x: 100, y: y, width: 200, height: 100))
        return markup
    }

    /// Turning a page hides its canvas rather than loading the next page into
    /// it, and turning back shows that same canvas, untouched.
    func testEachNotesPageKeepsItsOwnCanvas() throws {
        let store = try store()
        let model = NotebookEditorModel(store: store, notebook: try store.create())
        let controller = canvas(model)
        let first = controller.paper
        model.addPage()
        controller.show(page: model.current, revision: model.revision)
        let second = controller.paper
        XCTAssertFalse(first === second, "the new page has a canvas of its own")
        XCTAssertEqual(controller.papers.count, 2)
        XCTAssertTrue(first.view.isHidden, "only the page on screen is drawn")
        XCTAssertFalse(second.view.isHidden)

        let held = try marked(model.pages[1], at: 300)
        drawUnreported(held, on: controller)
        model.go(to: 0)
        controller.show(page: model.current, revision: model.revision)
        XCTAssertTrue(controller.paper === first, "turning back finds the same canvas")
        XCTAssertTrue(second.view.isHidden)
        XCTAssertEqual(second.markup, held, "a canvas turned away from keeps exactly what it held")
    }

    /// The fault on the iPad: ink PaperKit handed over only after its page was
    /// turned away from. It now arrives from that page's own canvas, onto that page.
    func testInkReportedAfterTurningAwayLandsOnItsOwnPage() async throws {
        let store = try store()
        let model = NotebookEditorModel(store: store, notebook: try store.create())
        let controller = canvas(model)
        let first = controller.paper
        model.addPage()
        controller.show(page: model.current, revision: model.revision)

        // The first page's canvas reports late, through its delegate.
        first.markup = try marked(model.pages[0], at: 200)
        XCTAssertFalse(NotebookPage.isBlank(model.pages[0]), "the late ink is the first page's")
        XCTAssertTrue(NotebookPage.isBlank(model.pages[1]), "and not the page on screen")
        XCTAssertEqual(model.marked, [0])

        await model.checkpoint()
        XCTAssertTrue(model.log.text.contains("late from turned-away page p1×1"), model.log.text)
        let reopened = NotebookEditorModel(store: store, notebook: try store.notebook(model.notebook.id))
        XCTAssertFalse(NotebookPage.isBlank(reopened.pages[0]))
        XCTAssertTrue(NotebookPage.isBlank(reopened.pages[1]))
        withExtendedLifetime(controller) {}
    }

    /// Save reads every page's canvas, not only the one on screen.
    func testSaveReadsEveryPagesCanvas() async throws {
        let store = try store()
        let model = NotebookEditorModel(store: store, notebook: try store.create())
        let controller = canvas(model)
        let first = controller.paper
        model.addPage()
        controller.show(page: model.current, revision: model.revision)
        // Ink the first page's canvas never reported at all.
        let delegate = first.delegate
        first.delegate = nil
        first.markup = try marked(model.pages[0], at: 200)
        first.delegate = delegate
        XCTAssertTrue(NotebookPage.isBlank(model.pages[0]), "the model has not been told")

        let files = await model.renderForSave()
        XCTAssertEqual(files.map(\.name), ["Notes p1.jpg"])
        XCTAssertTrue(model.log.text.contains("unreported until read") == false, "renderForSave alone writes no checkpoint")
        XCTAssertTrue(model.log.text.contains("entry pictures: p1.jpg · blank, left out p2"), model.log.text)
        await model.checkpoint()
        XCTAssertTrue(model.log.text.contains("unreported until read p1×1"), model.log.text)
        withExtendedLifetime(controller) {}
    }

    func testDeletingAPageDropsItsCanvas() throws {
        let store = try store()
        let model = NotebookEditorModel(store: store, notebook: try store.create())
        let controller = canvas(model)
        model.addPage()
        controller.show(page: model.current, revision: model.revision)
        let doomed = controller.paper
        model.deleteCurrentPage()
        controller.show(page: model.current, revision: model.revision)
        XCTAssertEqual(controller.papers.count, 1)
        XCTAssertNil(doomed.parent, "the deleted page's canvas is let go")
        XCTAssertFalse(controller.paper.view.isHidden)
    }

    func testANewPagesCanvasTakesTheChosenTool() throws {
        let store = try store()
        let model = NotebookEditorModel(store: store, notebook: try store.create())
        let controller = shown(model)
        controller.drawingToolbar.select(DrawingFavorite(kind: "marker", red: 1, width: 12))
        model.addPage()
        controller.show(page: model.current, revision: model.revision)
        XCTAssertEqual((controller.paper.drawingTool as? PKInkingTool)?.inkType, .marker)
        XCTAssertTrue(controller.paper.isFirstResponder, "the Pencil writes on the new page straight away")
    }

    /// Strokes no longer re-run the editor's SwiftUI body: once the page is
    /// marked and the status says it's saving, a stroke publishes nothing.
    func testAStrokeDoesNotRepublishTheEditor() throws {
        let store = try store()
        let model = NotebookEditorModel(store: store, notebook: try store.create())
        model.canvasChanged(try marked(model.pages[0], at: 100), page: 0)
        var published = 0
        let watching = model.objectWillChange.sink { published += 1 }
        model.canvasChanged(try marked(model.pages[0], at: 300), page: 0)
        model.canvasChanged(try marked(model.pages[0], at: 500), page: 0)
        XCTAssertEqual(published, 0)
        withExtendedLifetime(watching) {}
    }

    func testAPageAddedToAColumnKeepsInkTheCanvasHadNotReported() throws {
        let store = try store()
        let notebook = try columnIssue(store, pdf: try issuePDF(pages: 2), pageCount: 2)
        let model = NotebookEditorModel(store: store, notebook: notebook)
        let controller = canvas(model)
        drawUnreported(try inked(model.pages[0]), on: controller)
        model.addPage()
        controller.show(page: model.current, revision: model.revision)
        XCTAssertEqual(model.pageCount, 3)
        XCTAssertFalse(NotebookPage.isBlank(model.pages[0]), "the column keeps what was drawn on it")
        XCTAssertFalse(NotebookPage.isBlank(try XCTUnwrap(controller.paper.markup)), "and still shows it")
    }

}

@MainActor
final class NotebookNewspaperTests: XCTestCase {
    private func store() throws -> NotebookStore {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        addTeardownBlock { try? FileManager.default.removeItem(at: root) }
        return try NotebookStore(root: root)
    }

    /// An issue as the previous build left it: paged, each markup the shape
    /// of its PDF page, with something written on page 2.
    private func pagedIssue(_ store: NotebookStore) async throws -> Notebook {
        let pdfURL = FileManager.default.temporaryDirectory.appendingPathComponent("\(UUID().uuidString).pdf")
        try NewspaperFixture.makeIssue(at: pdfURL)
        let count = NewspaperFixture.shapes.count
        var paper = try store.createNewspaper(date: "2026-10-06", pdf: pdfURL, pageCount: count)
        paper.layout = nil
        try JSONEncoder().encode(paper).write(to: store.root.appendingPathComponent(paper.id + ".json"))
        let pdf = try XCTUnwrap(PDFDocument(url: XCTUnwrap(store.pdfURL(paper))))
        var pages: [Data] = []
        for index in 0..<count {
            var page = PaperMarkup(bounds: NotebookPage.bounds(for: pdf.page(at: index)))
            if index == 1 {
                page.insertNewShape(configuration: ShapeConfiguration(type: .rectangle), frame: CGRect(x: 200, y: 300, width: 400, height: 200))
            }
            pages.append(try await page.dataRepresentation())
        }
        return try store.checkpoint(paper.id, pages: pages, marked: [1], preview: Data([1]))
    }

    func testAHalfPageGoesUnderItsPageAndLaterInkStaysWithItsOwnPage() async throws {
        let store = try store()
        let model = NotebookEditorModel(store: store, notebook: try await pagedIssue(store))
        let count = model.pageCount
        let third = model.pageBounds(2)
        let inked = model.pages[1]
        model.go(to: 0)
        model.addSpaceBelow()
        XCTAssertEqual(model.sheets, [1])
        XCTAssertEqual(model.current, 1)
        XCTAssertEqual(model.pageCount, count + 1)
        XCTAssertEqual(model.pageBounds(1).width, NotebookColumn.width)
        XCTAssertEqual(model.pageBounds(1).height, (model.pageBounds(0).height / 2).rounded())
        // Page 2 and its ink moved down one, and page 3 is still page 3's shape.
        XCTAssertEqual(model.pages[2], inked)
        XCTAssertEqual(model.marked, [2])
        XCTAssertEqual(model.pageBounds(3), third)
        XCTAssertEqual(model.slots.map(\.height), (0..<model.pageCount).map { model.pageBounds($0).height })
        // A second one goes after the first.
        model.addSpaceBelow()
        XCTAssertEqual(model.sheets, [1, 2])
        XCTAssertEqual(model.name(at: 2), "1 notes 2")

        await model.checkpoint()
        let reopened = NotebookEditorModel(store: store, notebook: try store.notebook(model.notebook.id))
        XCTAssertEqual(reopened.sheets, [1, 2])
        XCTAssertFalse(NotebookPage.isBlank(reopened.pages[3]))
        XCTAssertEqual(reopened.pageBounds(1), model.pageBounds(1))

        reopened.go(to: 1)
        reopened.deleteCurrentPage()
        XCTAssertEqual(reopened.sheets, [1])
        XCTAssertEqual(reopened.current, 0)
        XCTAssertFalse(reopened.canDeleteCurrent, "issue pages stay")
        XCTAssertFalse(NotebookPage.isBlank(reopened.pages[2]))
    }

    func testAPageAndItsHalfPagesAreFiledAsOneTallPicture() async throws {
        let store = try store()
        let model = NotebookEditorModel(store: store, notebook: try await pagedIssue(store))
        model.go(to: 1)
        model.addSpaceBelow()
        model.addSpaceBelow()
        // Only the first is written on; the second is left out.
        var notes = model.pages[2]
        notes.insertNewShape(configuration: ShapeConfiguration(type: .ellipse),
                             frame: model.pageBounds(2).insetBy(dx: 300, dy: 100))
        model.canvasChanged(notes, page: 2)

        let files = await model.renderForSave()
        XCTAssertEqual(files.map { String($0.name.split(separator: " ").last ?? "") }, ["p1.jpg", "p2.jpg"])
        let picture = try XCTUnwrap(UIImage(data: files[1].data)?.cgImage)
        let page = model.pageBounds(1), sheet = model.pageBounds(2)
        XCTAssertEqual(picture.width, 2000)
        XCTAssertEqual(CGFloat(picture.height), (page.height + sheet.height) * 2000 / NotebookColumn.width, accuracy: 2)
    }

    /// An issue from before columns is already a markup per page: it opens
    /// as the stack, with nothing converted.
    func testAPagedIssueOpensAsAStackWithItsInkStillOnPageTwo() async throws {
        let store = try store()
        let paged = try await pagedIssue(store)
        let model = NotebookEditorModel(store: store, notebook: paged)
        XCTAssertTrue(model.isStack)
        XCTAssertEqual(model.pageCount, NewspaperFixture.shapes.count)
        XCTAssertEqual(model.pages.count, NewspaperFixture.shapes.count)
        XCTAssertFalse(NotebookPage.isBlank(model.pages[1]))
        XCTAssertTrue(NotebookPage.isBlank(model.pages[0]))
        await model.checkpoint()
        let saved = try store.notebook(paged.id)
        XCTAssertFalse(saved.isColumn)
        XCTAssertEqual(saved.markedPages, [1])
    }

    func testBackAfterAnAutosaveStillFindsTheWrittenPages() async throws {
        let store = try store()
        let pdfURL = FileManager.default.temporaryDirectory.appendingPathComponent("\(UUID().uuidString).pdf")
        try NewspaperFixture.makeIssue(at: pdfURL)
        // Never saved: the autosave is its first checkpoint and draws the
        // preview, so the preview is no reason for Back to save again.
        let paper = try columnIssue(store, pdf: pdfURL, pageCount: NewspaperFixture.shapes.count)
        let model = NotebookEditorModel(store: store, notebook: paper)
        var written = model.pages[0]
        written.insertNewShape(configuration: ShapeConfiguration(type: .ellipse),
                               frame: model.pageRect(2).insetBy(dx: 400, dy: 200))
        model.canvasChanged(written, page: 0)
        // The autosave writes the ink but leaves the marks; Back, with
        // nothing new to write, must still look for them.
        await model.checkpoint(final: false)
        await model.checkpoint()
        XCTAssertEqual(try store.notebook(model.notebook.id).markedPages, [2])
        XCTAssertEqual(model.marked, [2])
    }

    /// The sudoku case: marks written, erased, then something else written.
    /// Each save files what is on the pages now, no more and no less.
    func testWritingOnAPageFilesItAndRubbingItOutStopsFilingIt() async throws {
        let store = try store()
        let model = NotebookEditorModel(store: store, notebook: try await pagedIssue(store))
        await model.checkpoint()
        var written = model.pages[2]
        written.insertNewShape(configuration: ShapeConfiguration(type: .ellipse),
                               frame: model.pages[2].bounds.insetBy(dx: 400, dy: 200))
        model.canvasChanged(written, page: 2)
        await model.checkpoint()
        XCTAssertEqual(try store.notebook(model.notebook.id).markedPages, [1, 2])
        // Page 2's mark erased: it stops being filed.
        model.canvasChanged(PaperMarkup(bounds: model.pages[1].bounds), page: 1)
        await model.checkpoint()
        XCTAssertEqual(try store.notebook(model.notebook.id).markedPages, [2])
        // Then a puzzle worked on page 4, and back out: it is there on reopening.
        var puzzle = model.pages[3]
        puzzle.insertNewShape(configuration: ShapeConfiguration(type: .rectangle),
                              frame: model.pages[3].bounds.insetBy(dx: 300, dy: 300))
        model.canvasChanged(puzzle, page: 3)
        await model.checkpoint()
        let reopened = NotebookEditorModel(store: store, notebook: try store.notebook(model.notebook.id))
        XCTAssertTrue(NotebookPage.isBlank(reopened.pages[1]), "the erasure kept")
        XCTAssertFalse(NotebookPage.isBlank(reopened.pages[3]), "and the puzzle too")
        XCTAssertEqual(reopened.marked, [2, 3])
    }

    func testPagesStackAtFullWidthInTheirOwnShapes() async throws {
        let store = try store()
        let model = NotebookEditorModel(store: store, notebook: try await pagedIssue(store))
        var top: CGFloat = 0
        for (index, ratio) in NewspaperFixture.shapes.enumerated() {
            let slot = model.slots[index]
            XCTAssertEqual(slot.minY, top, "page \(index + 1) starts where the last one ended")
            XCTAssertEqual(slot.width, NotebookColumn.width)
            XCTAssertEqual(slot.height / slot.width, ratio, accuracy: 0.01, "page \(index + 1) keeps its shape")
            top = slot.maxY
            let rendered = await model.render(index, width: 600)
            let image = try XCTUnwrap(rendered)
            XCTAssertEqual(Double(image.height) / Double(image.width), Double(ratio), accuracy: 0.01)
        }
        XCTAssertEqual(NotebookColumn.bounds(of: model.slots).height, top)
    }

    /// Handwriting, not a big shape: a fine pen line, a light pencil line and
    /// a short tick, each on its own later page. Each page is filed.
    func testFineHandwritingOnLaterPagesIsFiled() async throws {
        let store = try store()
        let pdfURL = FileManager.default.temporaryDirectory.appendingPathComponent("\(UUID().uuidString).pdf")
        try NewspaperFixture.makeIssue(at: pdfURL)
        let paper = try columnIssue(store, pdf: pdfURL, pageCount: NewspaperFixture.shapes.count)
        let model = NotebookEditorModel(store: store, notebook: paper)
        XCTAssertTrue(model.isColumn)
        var written = model.pages[0]
        written.append(contentsOf: handwriting(in: model.pageRect(1), ink: PKInk(.pen, color: .black), width: 1, length: 200))
        written.append(contentsOf: handwriting(in: model.pageRect(2), ink: PKInk(.pencil, color: .darkGray), width: 2,
                                               length: 200, opacity: 0.25))
        written.append(contentsOf: handwriting(in: model.pageRect(3), ink: PKInk(.pen, color: .blue), width: 2, length: 12))
        model.canvasChanged(written, page: 0)
        await model.checkpoint()
        XCTAssertEqual(try store.notebook(model.notebook.id).markedPages, [1, 2, 3], "every written page is marked")
        let files = await model.renderForSave()
        let filed: [String] = files.map { String($0.name.split(separator: " ").last ?? "") }
        XCTAssertEqual(filed, ["p1.jpg", "p2.jpg", "p3.jpg", "p4.jpg"])
    }

    /// One pen stroke across the middle of `rect`.
    private func handwriting(in rect: CGRect, ink: PKInk, width: CGFloat, length: CGFloat,
                             opacity: CGFloat = 1) -> PKDrawing {
        let points: [PKStrokePoint] = (0..<12).map { i in
            let x = rect.midX + length * CGFloat(i) / 11
            return PKStrokePoint(location: CGPoint(x: x, y: rect.midY), timeOffset: Double(i) * 0.01,
                                 size: CGSize(width: width, height: width), opacity: opacity, force: 0.3,
                                 azimuth: 0, altitude: .pi / 2)
        }
        let path = PKStrokePath(controlPoints: points, creationDate: Date())
        return PKDrawing(strokes: [PKStroke(ink: ink, path: path)])
    }

    func testANewIssueIsAStackOfPages() throws {
        let store = try store()
        let pdfURL = FileManager.default.temporaryDirectory.appendingPathComponent("\(UUID().uuidString).pdf")
        try NewspaperFixture.makeIssue(at: pdfURL)
        let paper = try store.createNewspaper(date: "2026-10-06", pdf: pdfURL, pageCount: NewspaperFixture.shapes.count)
        let model = NotebookEditorModel(store: store, notebook: paper)
        XCTAssertTrue(model.isStack)
        XCTAssertFalse(model.isColumn)
        XCTAssertEqual(model.pages.count, NewspaperFixture.shapes.count, "a markup per page")
        for index in model.pages.indices {
            XCTAssertEqual(model.pages[index].bounds, model.pageBounds(index), "page \(index + 1) in its own shape")
            XCTAssertEqual(model.slots[index].size, model.pageBounds(index).size)
        }
        XCTAssertFalse(model.canDeleteCurrent)
    }

    /// The ink lands in the same place on the page whatever size the picture
    /// is: a 400-pixel preview used to show the page's top-left corner, and a
    /// 2000-pixel journal picture its ink shrunk into the corner.
    func testInkScalesWithThePicture() async throws {
        let store = try store()
        let model = NotebookEditorModel(store: store, notebook: try store.create())
        var page = model.pages[0]
        // A mark in the bottom-right quarter of an A4 page.
        let mark = CGRect(x: 900, y: 1400, width: 200, height: 200)
        page.insertNewShape(configuration: ShapeConfiguration(type: .rectangle), frame: mark)
        model.canvasChanged(page, page: 0)
        for width: CGFloat in [400, 1240, 2000] {
            let rendered = await model.render(0, width: width)
            let image = try XCTUnwrap(rendered)
            let scale = CGFloat(image.width) / NotebookPage.width
            let centre = CGPoint(x: mark.midX * scale, y: mark.midY * scale)
            let corner = CGPoint(x: 20 * scale, y: 20 * scale)
            XCTAssertTrue(isDark(image, at: centre), "the mark is where it was drawn at \(width)")
            XCTAssertFalse(isDark(image, at: corner), "and not shrunk into the corner at \(width)")
        }
    }

    /// Pencil ink on every page of a column lands where it was written in the
    /// picture of that page, at the preview's size, the page's own and the
    /// journal's. On an iPad the journal pictures had it shrunk towards the
    /// top-left corner, as if written on a smaller page.
    func testPencilInkLandsWhereItWasWrittenOnEveryPageAtEverySize() async throws {
        let store = try store()
        let pdfURL = FileManager.default.temporaryDirectory.appendingPathComponent("\(UUID().uuidString).pdf")
        try NewspaperFixture.makeIssue(at: pdfURL)
        let paper = try columnIssue(store, pdf: pdfURL, pageCount: NewspaperFixture.shapes.count)
        let model = NotebookEditorModel(store: store, notebook: paper)
        let pages = 0..<NewspaperFixture.shapes.count
        let widths: [CGFloat] = [400, 1240, 2000]
        var blank: [CGFloat: [CGImage]] = [:]
        for width in widths {
            for index in pages {
                let rendered = await model.render(index, width: width)
                blank[width, default: []].append(try XCTUnwrap(rendered))
            }
        }
        // A box in the lower right of each page, where shrinking shows.
        let marks = pages.map { index -> CGRect in
            let slot = model.pageRect(index)
            return CGRect(x: 900, y: slot.minY + slot.height * 0.6, width: 200, height: 100)
        }
        var written = model.pages[0]
        written.append(contentsOf: PKDrawing(strokes: marks.map(box)))
        model.canvasChanged(written, page: 0)
        let stored = model.pages[0].contentsRenderFrame

        for width in widths {
            for index in pages {
                let rendered = await model.render(index, width: width)
                let found = try XCTUnwrap(changed(from: blank[width]![index], to: XCTUnwrap(rendered)),
                                          "page \(index + 1) has its ink at \(width)")
                let slot = model.pageRect(index)
                let expected = marks[index].applying(NotebookEditorModel.pixelTransform(region: slot, width: width))
                // The pen's width, either side of the line.
                let slack = 8 * width / NotebookColumn.width + 2
                XCTAssertEqual(found.minX, expected.minX, accuracy: slack, "page \(index + 1) at \(width)")
                XCTAssertEqual(found.minY, expected.minY, accuracy: slack, "page \(index + 1) at \(width)")
                XCTAssertEqual(found.maxX, expected.maxX, accuracy: slack, "page \(index + 1) at \(width)")
                XCTAssertEqual(found.maxY, expected.maxY, accuracy: slack, "page \(index + 1) at \(width)")
            }
        }
        XCTAssertEqual(model.pages[0].contentsRenderFrame, stored, "drawing a picture doesn't move the ink")
        await model.checkpoint()
        XCTAssertEqual(model.marked, Set(pages), "every page counts as written on")
    }

    private func box(_ rect: CGRect) -> PKStroke {
        let corners = [CGPoint(x: rect.minX, y: rect.minY), CGPoint(x: rect.maxX, y: rect.minY),
                       CGPoint(x: rect.maxX, y: rect.maxY), CGPoint(x: rect.minX, y: rect.maxY)]
        let points = corners.enumerated().map { index, corner in
            PKStrokePoint(location: corner, timeOffset: Double(index) * 0.1, size: CGSize(width: 6, height: 6),
                          opacity: 1, force: 1, azimuth: 0, altitude: .pi / 2)
        }
        return PKStroke(ink: PKInk(.pen, color: .black), path: PKStrokePath(controlPoints: points, creationDate: Date()))
    }

    /// The pixels that differ between two pictures of the same size, or nil.
    private func changed(from before: CGImage, to after: CGImage) -> CGRect? {
        let a = CFDataGetBytePtr(before.dataProvider!.data!)!, b = CFDataGetBytePtr(after.dataProvider!.data!)!
        var minX = Int.max, minY = Int.max, maxX = -1, maxY = -1
        for y in 0..<after.height {
            for x in 0..<after.width {
                let o = y * after.bytesPerRow + x * 4
                let difference = abs(Int(a[o]) - Int(b[o])) + abs(Int(a[o + 1]) - Int(b[o + 1])) + abs(Int(a[o + 2]) - Int(b[o + 2]))
                if difference > 30 { minX = min(minX, x); minY = min(minY, y); maxX = max(maxX, x); maxY = max(maxY, y) }
            }
        }
        guard maxX >= 0 else { return nil }
        return CGRect(x: minX, y: minY, width: maxX - minX + 1, height: maxY - minY + 1)
    }

}
