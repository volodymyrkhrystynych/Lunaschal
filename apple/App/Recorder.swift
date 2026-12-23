import AVFoundation
import Combine
import LunaschalCore

@MainActor
final class Recorder: NSObject, ObservableObject, AVAudioRecorderDelegate {
    @Published private(set) var activeID: String?
    @Published private(set) var isStarting = false
    /// A clip whose microphone is off but which has not been kept or thrown
    /// away yet (`stopForReview`). Its capture stays on disk as `.recording`
    /// meanwhile, so a crash here leaves it as an interrupted clip with the
    /// audio retained, never lost.
    @Published private(set) var reviewID: String?
    /// How long the clip under review ran, in seconds.
    @Published private(set) var reviewLength: TimeInterval = 0
    var onChange: (() -> Void)?
    var onError: ((Error) -> Void)?
    /// A standalone clip that ends sooner than this is thrown away, whatever
    /// ended it. Only the Watch sets one: the phone's clips wait for Save, so
    /// it can already drop a stray one there.
    var minimumLength: TimeInterval?
    /// A clip went that way. Called before `onChange`.
    var onDiscarded: (() -> Void)?
    /// The Watch: a standalone clip that ends any way but a failure (Stop, an
    /// incoming call, the recorder running out) is held for Keep / Discard
    /// instead of being filed. The phone leaves this off.
    var reviewOnStop = false
    private let store: CaptureStore
    private var recorder: AVAudioRecorder?
    /// The phone's composer records into its draft; the Watch records whole entries.
    private var intoDraft = false

    init(store: CaptureStore) {
        self.store = store
        super.init()
        NotificationCenter.default.addObserver(self, selector: #selector(interrupted),
            name: AVAudioSession.interruptionNotification, object: nil)
    }

    deinit { NotificationCenter.default.removeObserver(self) }

    /// Records a clip into the Capture tab's draft, or with `entryID` into the
    /// draft of the server entry being edited. Stopping keeps it there; only
    /// Save sends it, as part of that entry.
    func startClip(transcribe: Bool, into entryID: String? = nil) async {
        await begin(intoDraft: true, mode: transcribe ? .transcribe : .record, entryID: entryID)
    }

    /// Records a standalone entry: stopping saves it and queues it for sync.
    /// A fic and chapter make it reading commentary on that chapter, fixed
    /// now rather than at upload, since the reader may move on mid-sentence.
    /// `asTodo` is the Watch's To-do button: the entry also becomes a to-do.
    func start(mode: CaptureMode, ficID: String? = nil, chapterID: String? = nil, asTodo: Bool = false) async {
        await begin(intoDraft: false, mode: mode, ficID: ficID, chapterID: chapterID, asTodo: asTodo)
    }

    private func begin(intoDraft draft: Bool, mode: CaptureMode,
                       ficID: String? = nil, chapterID: String? = nil, entryID: String? = nil,
                       asTodo: Bool = false) async {
        // A clip waiting for Keep / Discard is decided before another starts.
        guard activeID == nil, reviewID == nil, !isStarting else { return }
        isStarting = true
        defer { isStarting = false }
        var capture: Capture?
        var clip: CaptureClip?
        do {
            let available = (try FileManager.default.attributesOfFileSystem(forPath: store.root.path)[.systemFreeSize] as? NSNumber)?.int64Value ?? 0
            guard available > 32 * 1024 * 1024 else {
                throw RecorderError.message("Free some device storage before starting a recording. Saved audio has been kept.")
            }
            let permission = await AVAudioApplication.requestRecordPermission()
            guard permission else {
                throw RecorderError.message("Allow microphone access in Settings to record.")
            }
            let session = AVAudioSession.sharedInstance()
            #if os(watchOS)
            try session.setCategory(.record, mode: .default)
            #else
            try session.setCategory(.playAndRecord, mode: .default, options: [.defaultToSpeaker])
            #endif
            try session.setActive(true)
            // Commit the identity before opening the audio file. After a crash,
            // there is still a manifest (or draft row) explaining whose recording this is.
            let url: URL, id: String
            if draft {
                let item = try store.beginClip(transcribe: mode == .transcribe, into: entryID)
                clip = item
                url = try store.clipURL(item); id = item.attachmentID
            } else {
                let item = Capture(mode: mode, ficID: ficID, chapterID: chapterID, asTodo: asTodo)
                try store.save(item)
                capture = item
                url = try store.audioURL(item); id = item.id
            }
            let audio = try AVAudioRecorder(url: url, settings: [
                AVFormatIDKey: kAudioFormatMPEG4AAC,
                AVSampleRateKey: 44100,
                AVNumberOfChannelsKey: 1,
                AVEncoderBitRateKey: 64000
            ])
            audio.delegate = self
            guard audio.prepareToRecord(), audio.record() else {
                throw RecorderError.message("Could not start the recorder.")
            }
            recorder = audio
            intoDraft = draft
            activeID = id
            onChange?()
        } catch {
            if let clip { do { try store.discard(clip) } catch { onError?(error) } }
            if var item = capture {
                item.state = .interrupted
                item.lastError = error.localizedDescription
                do { try store.save(item) } catch { onError?(error) }
            }
            try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
            onChange?()
            onError?(error)
        }
    }

    func stop() {
        guard let id = activeID else { return }
        activeID = nil
        // Read first: a stopped recorder reports zero.
        let length = recorder?.currentTime ?? 0
        recorder?.stop()
        recorder = nil
        do {
            if intoDraft { try store.finishClip(id) }
            else if isStray(length) { try store.discardRecording(id); onDiscarded?() }
            else { try store.finishRecording(id) }
        } catch { onError?(error) }
        try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
        onChange?()
    }

    /// Stops the microphone and holds the clip for a decision: `keep()` files
    /// it as `stop()` would, `discard()` deletes it. The Watch uses this so a
    /// press made half asleep cannot file hours of nothing. A clip too short to
    /// have been meant is thrown away at once, with nothing to decide. A draft
    /// clip (the phone's composer) is not asked about: Save is its keep.
    func stopForReview() {
        guard let id = activeID else { return }
        guard !intoDraft else { stop(); return }
        activeID = nil
        // Read first: a stopped recorder reports zero.
        let length = recorder?.currentTime ?? 0
        recorder?.stop()
        recorder = nil
        try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
        if isStray(length) {
            do { try store.discardRecording(id); onDiscarded?() } catch { onError?(error) }
        } else {
            // Written down so a relaunch asks again rather than leaving an
            // interrupted clip for a manual recovery.
            do { try store.holdForReview(id, length: length) } catch { onError?(error) }
            reviewLength = length
            reviewID = id
        }
        onChange?()
    }

    /// After a relaunch: the clip that was waiting for Keep / Discard, if any.
    func restoreHeldReview() {
        guard reviewID == nil, activeID == nil, let held = store.heldReview() else { return }
        reviewLength = held.length
        reviewID = held.id
        onChange?()
    }

    /// Files the clip under review.
    func keep() {
        guard let id = reviewID else { return }
        reviewID = nil
        store.clearHeldReview()
        do { try store.finishRecording(id) } catch { onError?(error) }
        onChange?()
    }

    /// Deletes the clip under review.
    func discard() {
        guard let id = reviewID else { return }
        reviewID = nil
        store.clearHeldReview()
        do { try store.discardRecording(id) } catch { onError?(error) }
        onChange?()
    }

    /// The clip ended without anyone pressing Stop.
    private func endedBySystem() {
        if reviewOnStop { stopForReview() } else { stop() }
    }

    @objc nonisolated private func interrupted(_ notification: Notification) {
        guard let type = notification.userInfo?[AVAudioSessionInterruptionTypeKey] as? UInt,
              type == AVAudioSession.InterruptionType.began.rawValue else { return }
        Task { @MainActor in self.endedBySystem() }
    }

    nonisolated func audioRecorderDidFinishRecording(_ recorder: AVAudioRecorder, successfully flag: Bool) {
        Task { @MainActor in
            // Ignore the delegate callback from a recording we already stopped.
            guard self.recorder === recorder else { return }
            if flag { self.endedBySystem() }
            else { self.fail("Recording stopped unexpectedly. Its original file has been kept.") }
        }
    }

    nonisolated func audioRecorderEncodeErrorDidOccur(_ recorder: AVAudioRecorder, error: Error?) {
        Task { @MainActor in
            guard self.recorder === recorder else { return }
            self.fail(error?.localizedDescription ?? "Audio encoding failed.")
        }
    }

    private func isStray(_ length: TimeInterval) -> Bool {
        !intoDraft && ShortRecording.shouldDiscard(duration: length, minimum: minimumLength)
    }

    private func fail(_ message: String) {
        guard let id = activeID else { return }
        activeID = nil
        let length = recorder?.currentTime ?? 0
        recorder?.stop()
        recorder = nil
        if isStray(length) {
            do { try store.discardRecording(id); onDiscarded?() } catch { onError?(error) }
            try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
            onChange?()
            return
        }
        do {
            if intoDraft {
                try store.interruptClip(id)
            } else {
                var item = try store.load(id)
                item.state = .interrupted
                item.lastError = message
                try store.save(item)
            }
        } catch { onError?(error) }
        try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
        onChange?()
        onError?(RecorderError.message(message))
    }
}

enum RecorderError: LocalizedError {
    case message(String)
    var errorDescription: String? {
        switch self { case let .message(value): return value }
    }
}
