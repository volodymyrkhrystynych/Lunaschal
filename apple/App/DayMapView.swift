import LunaschalCore
import MapKit
import PencilKit
import SwiftUI

/// A day's trail on a real map, with everything recorded that day pinned
/// where the phone was, and a drawing layer on top.
///
/// The drawing is stored in latitude/longitude (LunaschalCore's MapDrawing):
/// a PencilKit canvas collects one stroke at a time while Draw is on, and the
/// moment it ends its points are converted through the map's own projection
/// and the canvas is cleared. Saved strokes are then map polylines, so they
/// stay on the streets they were drawn over through every pan and zoom, and
/// the server paints the same strokes into the feed card's picture.
struct DayMapView: View {
    @ObservedObject var model: CaptureModel
    let day: LocationDay
    /// The feed card's picture, shown if the map's data can't be had offline.
    let fallback: UIImage?
    @Environment(\.dismiss) private var dismiss

    @State private var geo: DayGeo?
    @State private var loaded = false
    @State private var session: MapDrawingSession?
    @State private var camera: MapCameraPosition = .automatic
    @State private var mode: Mode = .look
    @State private var tool: MapStroke.Tool = .pen
    @State private var color = DayMapView.palette[0]
    @State private var selected: GeoPin?
    @State private var status: String?
    @State private var saving = false

    enum Mode: Equatable { case look, draw, erase }

    static let palette = ["#dc2626", "#2563eb", "#16a34a", "#facc15", "#111827"]

    var body: some View {
        NavigationStack {
            content
                .navigationTitle(title)
                .navigationBarTitleDisplayMode(.inline)
                .toolbar {
                    ToolbarItem(placement: .confirmationAction) {
                        Button("Done") { Task { await close() } }.disabled(saving)
                    }
                    if session != nil {
                        ToolbarItem(placement: .topBarLeading) {
                            Button(mode == .look ? "Draw" : "Stop drawing") {
                                mode = mode == .look ? .draw : .look
                                if mode == .look { Task { await save() } }
                            }
                            .accessibilityIdentifier("day-map-draw")
                        }
                    }
                }
        }
        .task { await load() }
    }

    @ViewBuilder private var content: some View {
        if let geo, let session {
            ZStack(alignment: .bottom) {
                map(geo, strokes: session.strokes)
                VStack(spacing: 8) {
                    if let selected { pinCard(selected) }
                    if let status {
                        Text(status).font(.footnote).padding(8)
                            .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 8))
                    }
                    if mode != .look { drawingBar }
                    legend(geo)
                }
                .padding()
            }
        } else if loaded {
            VStack(spacing: 12) {
                if let fallback { Image(uiImage: fallback).resizable().scaledToFit() }
                Text("Connect to your server to open this day's map.")
                    .font(.footnote).foregroundStyle(.secondary)
            }
            .padding()
        } else {
            ProgressView()
        }
    }

    // MARK: The map

    private func map(_ geo: DayGeo, strokes: [MapStroke]) -> some View {
        MapReader { proxy in
            Map(position: $camera, interactionModes: mode == .look ? .all : []) {
                ForEach(Array(geo.lines.enumerated()), id: \.offset) { _, line in
                    let coords = line.coords.map { CLLocationCoordinate2D(latitude: $0[0], longitude: $0[1]) }
                    if line.style == "track" {
                        MapPolyline(coordinates: coords)
                            .stroke(.white, style: StrokeStyle(lineWidth: 8, lineCap: .round, lineJoin: .round))
                        MapPolyline(coordinates: coords)
                            .stroke(Self.route, style: StrokeStyle(lineWidth: 5, lineCap: .round, lineJoin: .round))
                    } else {
                        MapPolyline(coordinates: coords)
                            .stroke(Self.route.opacity(0.65), style: StrokeStyle(lineWidth: 3, dash: [8, 6]))
                    }
                }
                ForEach(Array(geo.points.enumerated()), id: \.offset) { _, point in
                    Annotation("", coordinate: CLLocationCoordinate2D(latitude: point[0], longitude: point[1])) {
                        Circle().fill(Self.route).frame(width: 8, height: 8)
                            .overlay(Circle().stroke(.white, lineWidth: 2))
                    }
                }
                ForEach(Array(geo.stays.enumerated()), id: \.offset) { _, stay in
                    Annotation("", coordinate: CLLocationCoordinate2D(latitude: stay.lat, longitude: stay.lon)) {
                        Circle().fill(Self.roleColor(stay.role)).frame(width: 14, height: 14)
                            .overlay(Circle().stroke(.white, lineWidth: 3))
                    }
                }
                ForEach(geo.pins) { pin in
                    Annotation(pin.label, coordinate: CLLocationCoordinate2D(latitude: pin.lat, longitude: pin.lon)) {
                        Button { selected = selected == pin ? nil : pin } label: {
                            Image(systemName: Self.symbol(pin.kind))
                                .font(.caption.weight(.bold)).foregroundStyle(.white)
                                .frame(width: 26, height: 26)
                                .background(Self.pinColor(pin.kind),
                                            in: pin.kind == "calendar"
                                                ? AnyShape(RoundedRectangle(cornerRadius: 6)) : AnyShape(Circle()))
                                .overlay {
                                    (pin.kind == "calendar" ? AnyShape(RoundedRectangle(cornerRadius: 6)) : AnyShape(Circle()))
                                        .stroke(.white, lineWidth: 2)
                                }
                        }
                        .buttonStyle(.plain)
                        .accessibilityLabel("\(Self.kindName(pin.kind)): \(pin.label)")
                    }
                    .annotationTitles(.hidden)
                }
                ForEach(strokes) { stroke in
                    let coords = stroke.points.map { CLLocationCoordinate2D(latitude: $0[0], longitude: $0[1]) }
                    MapPolyline(coordinates: coords)
                        .stroke(Color(hex: Self.hex(stroke.color)).opacity(stroke.tool == .highlight ? 0.35 : 1),
                                style: StrokeStyle(lineWidth: stroke.width, lineCap: .round, lineJoin: .round))
                }
            }
            .mapStyle(.standard(pointsOfInterest: .excludingAll))
            .overlay {
                switch mode {
                case .draw:
                    MapInkCanvas(tool: tool, color: UIColor(Color(hex: Self.hex(color))), width: width) { points in
                        finish(points, proxy: proxy)
                    }
                case .erase:
                    Color.clear.contentShape(Rectangle())
                        .gesture(DragGesture(minimumDistance: 0).onChanged { value in
                            erase(at: value.location, proxy: proxy)
                        })
                case .look:
                    EmptyView()
                }
            }
        }
    }

    private var width: Double { tool == .highlight ? 18 : 4 }

    private var drawingBar: some View {
        HStack(spacing: 14) {
            Picker("Tool", selection: Binding(
                get: { mode == .erase ? "erase" : tool.rawValue },
                set: { value in
                    if value == "erase" { mode = .erase } else {
                        mode = .draw
                        tool = MapStroke.Tool(rawValue: value) ?? .pen
                    }
                })) {
                Image(systemName: "pencil.tip").tag("pen").accessibilityLabel("Pen")
                Image(systemName: "highlighter").tag("highlight").accessibilityLabel("Highlighter")
                Image(systemName: "eraser").tag("erase").accessibilityLabel("Eraser")
            }
            .pickerStyle(.segmented).frame(maxWidth: 160)
            ForEach(Self.palette, id: \.self) { hex in
                Button { color = hex; if mode == .erase { mode = .draw } } label: {
                    Circle().fill(Color(hex: Self.hex(hex))).frame(width: 22, height: 22)
                        .overlay(Circle().stroke(.primary, lineWidth: color == hex ? 2 : 0).padding(-3))
                }
                .buttonStyle(.plain)
                .accessibilityLabel("Colour \(hex)")
            }
            Button { session?.undo(); keepDraft() } label: { Image(systemName: "arrow.uturn.backward") }
                .disabled(!(session?.canUndo ?? false)).accessibilityLabel("Undo")
            Button { session?.redo(); keepDraft() } label: { Image(systemName: "arrow.uturn.forward") }
                .disabled(!(session?.canRedo ?? false)).accessibilityLabel("Redo")
        }
        .padding(10)
        .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 12))
    }

    private func legend(_ geo: DayGeo) -> some View {
        let kinds = ["journal", "food", "spending", "calendar"].filter { kind in geo.pins.contains { $0.kind == kind } }
        return HStack(spacing: 12) {
            ForEach(kinds, id: \.self) { kind in
                Label(Self.kindName(kind), systemImage: Self.symbol(kind))
                    .font(.caption2).foregroundStyle(Self.pinColor(kind))
            }
        }
        .padding(.horizontal, 10).padding(.vertical, 6)
        .background(.regularMaterial, in: Capsule())
        .opacity(kinds.isEmpty ? 0 : 1)
    }

    private func pinCard(_ pin: GeoPin) -> some View {
        HStack {
            Image(systemName: Self.symbol(pin.kind)).foregroundStyle(Self.pinColor(pin.kind))
            VStack(alignment: .leading) {
                Text(pin.label.isEmpty ? Self.kindName(pin.kind) : pin.label).font(.subheadline).lineLimit(2)
                Text(Date(timeIntervalSince1970: pin.ts).formatted(date: .omitted, time: .shortened))
                    .font(.caption).foregroundStyle(.secondary)
            }
            Spacer()
            Button { selected = nil } label: { Image(systemName: "xmark") }.accessibilityLabel("Close")
        }
        .padding(10)
        .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 12))
    }

    // MARK: Drawing

    private func finish(_ points: [CGPoint], proxy: MapProxy) {
        let simple = MapStrokeGeometry.simplify(points.map { (Double($0.x), Double($0.y), 0) }, tolerance: 1.5)
        let coords: [[Double]] = simple.compactMap { p in
            proxy.convert(CGPoint(x: p.x, y: p.y), from: .local).map { [$0.latitude, $0.longitude] }
        }
        guard !coords.isEmpty else { return }
        session?.add(MapStroke(tool: tool, color: color, width: width, points: coords))
        keepDraft()
    }

    private func erase(at point: CGPoint, proxy: MapProxy) {
        guard let strokes = session?.strokes else { return }
        let hit = strokes.filter { stroke in
            let line = stroke.points.compactMap { p in
                proxy.convert(CLLocationCoordinate2D(latitude: p[0], longitude: p[1]), to: .local)
                    .map { (x: Double($0.x), y: Double($0.y)) }
            }
            return MapStrokeGeometry.hits((Double(point.x), Double(point.y)), line: line,
                                          radius: max(14, stroke.width / 2 + 6))
        }
        guard !hit.isEmpty else { return }
        session?.erase(Set(hit.map(\.id)))
        keepDraft()
    }

    private func keepDraft() {
        status = nil
        if let session { try? model.mapDrawingDrafts.store(session, day: day.date) }
    }

    // MARK: Loading and saving

    private func load() async {
        let fresh = await model.dayGeo(day.date)
        geo = fresh
        loaded = true
        guard let fresh else { return }
        var start = MapDrawingSession(base: fresh.drawing)
        // An edit left unsent last time is replayed onto what the server has now.
        if var draft = model.mapDrawingDrafts.load(day.date) {
            if draft.base != fresh.drawing { draft.rebase(onto: fresh.drawing) }
            start = draft
        }
        session = start
        camera = Self.frame(fresh)
        if start.hasChanges { await save() }
    }

    private func save() async {
        guard let current = session, current.hasChanges, !saving else { return }
        saving = true
        let (saved, message) = await model.saveDrawing(current, date: day.date)
        // Strokes drawn while the save was in flight are kept: only replace
        // the session if nothing changed under it.
        if session == current { session = saved }
        status = message
        saving = false
    }

    private func close() async {
        mode = .look
        await save()
        dismiss()
    }

    // MARK: Look

    private var title: String {
        guard let date = DayKey.date(day.date) else { return day.date }
        return date.formatted(.dateTime.weekday(.wide).month(.abbreviated).day())
    }

    static func frame(_ geo: DayGeo) -> MapCameraPosition {
        let coords = geo.coordinates
        guard let first = coords.first else { return .automatic }
        var minLat = first.lat, maxLat = first.lat, minLon = first.lon, maxLon = first.lon
        for c in coords {
            minLat = min(minLat, c.lat); maxLat = max(maxLat, c.lat)
            minLon = min(minLon, c.lon); maxLon = max(maxLon, c.lon)
        }
        let center = CLLocationCoordinate2D(latitude: (minLat + maxLat) / 2, longitude: (minLon + maxLon) / 2)
        let span = MKCoordinateSpan(latitudeDelta: max((maxLat - minLat) * 1.4, 0.004),
                                    longitudeDelta: max((maxLon - minLon) * 1.4, 0.004))
        return .region(MKCoordinateRegion(center: center, span: span))
    }

    // backend/location/render.py's colours, so the map and the card agree.
    static let route = Color(hex: 0x2563EB)

    static func pinColor(_ kind: String) -> Color {
        switch kind {
        case "food": return Color(hex: 0xDB2777)
        case "spending": return Color(hex: 0xCA8A04)
        case "calendar": return Color(hex: 0x0D9488)
        default: return Color(hex: 0xEA580C)
        }
    }

    static func roleColor(_ role: String?) -> Color {
        switch role {
        case "home": return Color(hex: 0x16A34A)
        case "work": return Color(hex: 0x9333EA)
        default: return route
        }
    }

    static func symbol(_ kind: String) -> String {
        switch kind {
        case "food": return "fork.knife"
        case "spending": return "creditcard"
        case "calendar": return "calendar"
        default: return "book"
        }
    }

    static func kindName(_ kind: String) -> String {
        switch kind {
        case "food": return "Meal"
        case "spending": return "Purchase"
        case "calendar": return "Event"
        default: return "Entry"
        }
    }

    static func hex(_ string: String) -> UInt32 {
        UInt32(string.dropFirst(), radix: 16) ?? 0
    }
}

/// A transparent PencilKit canvas that hands over each finished stroke as
/// screen points and clears itself: the map, not the canvas, keeps the ink.
private struct MapInkCanvas: UIViewRepresentable {
    let tool: MapStroke.Tool
    let color: UIColor
    let width: Double
    let onStroke: ([CGPoint]) -> Void

    func makeCoordinator() -> Coordinator { Coordinator(onStroke: onStroke) }

    func makeUIView(context: Context) -> PKCanvasView {
        let canvas = PKCanvasView()
        canvas.backgroundColor = .clear
        canvas.isOpaque = false
        canvas.drawingPolicy = .anyInput
        canvas.delegate = context.coordinator
        canvas.accessibilityIdentifier = "day-map-canvas"
        configure(canvas)
        return canvas
    }

    func updateUIView(_ canvas: PKCanvasView, context: Context) {
        context.coordinator.onStroke = onStroke
        configure(canvas)
    }

    private func configure(_ canvas: PKCanvasView) {
        canvas.tool = PKInkingTool(tool == .highlight ? .marker : .pen,
                                   color: tool == .highlight ? color.withAlphaComponent(0.35) : color,
                                   width: width)
    }

    final class Coordinator: NSObject, PKCanvasViewDelegate {
        var onStroke: ([CGPoint]) -> Void

        init(onStroke: @escaping ([CGPoint]) -> Void) { self.onStroke = onStroke }

        func canvasViewDrawingDidChange(_ canvas: PKCanvasView) {
            guard let stroke = canvas.drawing.strokes.last else { return }
            let points = stroke.path.map { $0.location.applying(stroke.transform) }
            // Clearing fires this again with no strokes, which the guard above ignores.
            canvas.drawing = PKDrawing()
            if !points.isEmpty { onStroke(points) }
        }
    }
}
