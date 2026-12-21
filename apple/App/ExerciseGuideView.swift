import SwiftUI
import LunaschalCore

/// The two poses of an exercise side by side, start then finish, drawn from
/// the guide's joints (already in a 100 x 100 box, y down).
struct ExerciseDiagram: View {
    let guide: ExerciseGuide
    private let side: CGFloat = 84

    var body: some View {
        HStack(spacing: 2) {
            ForEach(Array(guide.frames.enumerated()), id: \.offset) { _, frame in
                VStack(spacing: 0) {
                    Canvas { context, size in draw(frame, in: context, size: size) }
                        .frame(width: side, height: side)
                    Text(frame.label).font(.caption2).foregroundStyle(.secondary)
                }
            }
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(guide.spokenLabel)
    }

    private func draw(_ frame: ExerciseFrame, in context: GraphicsContext, size: CGSize) {
        let scale = min(size.width, size.height) / 100
        func point(_ p: ExercisePoint) -> CGPoint { CGPoint(x: p.x * scale, y: p.y * scale) }
        func line(_ points: [ExercisePoint], _ shading: GraphicsContext.Shading) {
            guard let first = points.first else { return }
            var path = Path()
            path.move(to: point(first))
            for p in points.dropFirst() { path.addLine(to: point(p)) }
            context.stroke(path, with: shading,
                           style: StrokeStyle(lineWidth: 3.2 * scale, lineCap: .round, lineJoin: .round))
        }
        var floor = Path()
        floor.move(to: CGPoint(x: 6 * scale, y: guide.ground * scale))
        floor.addLine(to: CGPoint(x: 94 * scale, y: guide.ground * scale))
        context.stroke(floor, with: .color(Color.secondary.opacity(0.4)), lineWidth: 1.5 * scale)
        if let far = frame.leg2 {
            line([frame.hip, far.knee, far.ankle, far.toe], .color(Color.secondary.opacity(0.6)))
        }
        line([frame.neck, frame.hip], .foreground)
        line([frame.hip, frame.knee, frame.ankle, frame.toe], .foreground)
        line([frame.neck, frame.elbow, frame.wrist], .color(Color.accentColor))
        let r = guide.headR * scale
        let head = point(frame.head)
        context.stroke(Path(ellipseIn: CGRect(x: head.x - r, y: head.y - r, width: 2 * r, height: 2 * r)),
                       with: .foreground, lineWidth: 2.6 * scale)
        if let bell = frame.bell {
            let b = point(bell)
            let br = guide.bellR * scale
            context.fill(Path(ellipseIn: CGRect(x: b.x - br, y: b.y - br, width: 2 * br, height: 2 * br)),
                         with: .color(.red))
        }
    }
}

/// How to do one exercise: the diagram, what it uses and the form cues.
struct ExerciseHowTo: View {
    let guide: ExerciseGuide

    var body: some View {
        HStack(alignment: .top, spacing: 12) {
            ExerciseDiagram(guide: guide)
            VStack(alignment: .leading, spacing: 3) {
                Text(guide.equipmentLine).font(.caption).foregroundStyle(.secondary)
                ForEach(guide.cues, id: \.self) { cue in
                    Text("• \(cue)").font(.caption).fixedSize(horizontal: false, vertical: true)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .padding(8)
        .background(Color.secondary.opacity(0.1), in: RoundedRectangle(cornerRadius: 8))
        .accessibilityIdentifier("gaming-exercise-guide")
    }
}
