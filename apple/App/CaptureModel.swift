import Foundation
import SwiftUI
import LunaschalCore
import AVFoundation
import UIKit
import UniformTypeIdentifiers

@MainActor
final class CaptureModel: ObservableObject {
    @Published private(set) var captures: [Capture] = []
    /// What the Capture tab has staged (clips, photos, files) and not yet saved.
    @Published private(set) var draft = CaptureDraft()
    /// What is staged on server entries being edited, by entry id.
    @Published private(set) var entryDrafts: [String: CaptureDraft] = [:]
    @Published private(set) var server: URL?
    @Published private(set) var signedIn = false
    @Published private(set) var syncing = false
    @Published private(set) var signingIn = false
    @Published var message: String?
    @Published var refreshingFics = false
    @Published var importingFic = false
    @Published private(set) var syncMessage: String?
    @Published var backgroundStatus = "Background sync is idle."
    var onBackgroundSyncNeeded: (() -> Void)?
    private var backgroundSyncing = false
    @Published private(set) var journalRecords: [SyncChange] = []
    @Published private(set) var journalCount = 0
    /// Each loaded journal entry's attachments, in the server's order.
    @Published private(set) var journalAttachments: [String: [JournalAttachmentItem]] = [:]
    /// "Fic › Chapter" for each entry that is commentary on one, by entry id.
    @Published private(set) var journalFicLabels: [String: [String]] = [:]
    /// The food log's meals in the feed, and each one's media.
    @Published private(set) var foodRecords: [SyncChange] = []
    @Published private(set) var foodMedia: [String: [JournalAttachmentItem]] = [:]
    @Published private(set) var spendingRecords: [SyncChange] = []
    @Published private(set) var spendingMedia: [String: [JournalAttachmentItem]] = [:]
    /// Calendar occurrences that can border a run of the journal feed, as on the web.
    @Published private(set) var journalOccurrences: [CalendarOccurrence] = []
    /// Series templates and their exceptions; the calendar expands them per view.
    /// Events made here and not yet on the server are laid over the replica's.
    @Published private(set) var calendarEvents: [CalendarEvent] = []
    @Published private(set) var pendingCalendarIDs: Set<String> = []
    @Published private(set) var calendarExceptions: [CalendarException] = []
    /// Wake and sleep per day key: the server's last answer with queued hand-set times on top.
    @Published private(set) var sleepDays: [String: SleepDay] = [:]
    /// Each day's in-app reading, for the day view's reading rail.
    @Published private(set) var readingDays: [String: [CalendarReadingSpan]] = [:]
    /// Each day's work / leisure / mix, for the activity rail beside the reading one.
    @Published private(set) var activityDays: [String: [CalendarActivitySpan]] = [:]
    /// The latest switch from this phone, the Watch or the server, whichever
    /// was made last. Nil until the first.
    @Published private(set) var activitySwitch: ActivitySwitch?
    /// The habit counts the Todo model last published, for the Watch's glance.
    private var watchHabits: (day: String, rows: [HabitWidgetRow])?
    private var journalLimit = 200
    private var journalQuery = ""
    @Published private(set) var pendingEdits: [PendingEdit] = []
    @Published private(set) var downloadingLibrary = false
    @Published private(set) var libraryMessage: String?
    @Published private(set) var libraryBytes: Int64 = 0
    @Published private(set) var libraryTextBytes: Int64 = 0
    /// Fics opened but not yet on the device, the one downloading first.
    @Published private(set) var ficQueue = FicQueue()
    @Published private(set) var ficDownload: FicDownloadStatus?
    @Published private(set) var ficErrors: [String: String] = [:]
    /// Bumped each time a fic page lands, so an open book redraws its chapters.
    @Published private(set) var ficDownloadRevision = 0
    /// Bumped when this device files, rates, shelves or marks something read,
    /// so library screens show it before any sync has run.
    @Published private(set) var libraryRevision = 0
    /// The Daily tab: what this device has logged, and the server's record of today.
    @Published private(set) var dailyLogs: [DailyLog] = []
    @Published private(set) var dailyStatus: DailyStatus?
    @Published private(set) var selfieThumbnail: (id: String, data: Data)?
    /// The last weather the server sent, kept on disk so it shows offline.
    @Published private(set) var weather: WeatherDay?
    @Published private(set) var sleepWeek: SleepWeek?
    @Published private(set) var sleepError: String?
    private var weatherFetchedAt: Date?
    /// Saved places and the Home/Work periods over them (PlacesModel.swift),
    /// the Journal's day cards, and the weekly patterns: all fetched, all kept
    /// on disk so they show offline.
    @Published var places = PlacesSnapshot()
    @Published var locationDays: [LocationDay] = []
    /// Each finished month's movement as a video (backend/location/timelapse.py).
    @Published var timelapses: [MonthTimelapse] = []
    /// Day-map drawings being sent, by day (PlacesModel.swift).
    var savingMapEditors: [String: DayMapEditor] = [:]
    @Published var locationPatterns: LocationPatterns?
    let location = LocationProvider()
    /// The Workout page: queued sets, and the server's recent exercises and workouts.
    @Published private(set) var workoutLogs: [WorkoutLog] = []
    @Published private(set) var recentExercises: [RecentExercise] = []
    @Published private(set) var recentWorkouts: [WorkoutSession] = []
    let workouts: WorkoutStore
    private let workoutSyncer: WorkoutSync
    /// Work / leisure / mix switches from this phone and the Watch that the
    /// server hasn't had yet.
    private let activityOutbox: ActivityStore
    private let activitySyncer: ActivitySync
    /// Chat voice messages not yet on the server, and whatever the last pass said about them.
    @Published private(set) var chatRecordingQueue: [ChatRecording] = []
    let chatRecordings: ChatRecordingStore
    private let chatRecordingSyncer: ChatRecordingSync
    /// To-dos said into the Todo tab's mic, until the server has the clip.
    @Published private(set) var todoRecordingQueue: [TodoRecording] = []
    let todoRecordings: TodoRecordingStore
    private let todoRecordingSyncer: TodoRecordingSync
    /// Todo tab changes the server hasn't had yet, and what it last turned down.
    @Published private(set) var todoQueue: [TodoOp] = []
    @Published var todoRefusals: [String] = []
    let todoOutbox: TodoOutbox
    /// Ticks made on the Home Screen widgets that the widget couldn't send
    /// itself; moved into `todoOutbox` on each pass. Nil without the App Group.
    let widgetTodoOutbox: TodoOutbox?
    let ficImports: FicImportOutbox
    let screenshots: ScreenshotOutbox
    private let todoSyncer: TodoSync
    let writingStore: WritingStore
    let writingClips: WritingDictationStore
    let writingPhotos: WritingPhotoStore
    let writingTime: WritingTimeStore
    private let writingSyncer: WritingSync
    private let writingDictationSyncer: WritingDictationSync
    /// Moves when a pass may have changed a book, for screens showing one.
    @Published private(set) var writingTick = 0
    /// What the server wouldn't take, until a Writing screen has shown it.
    @Published var writingRefusals: [String] = []
    /// The editor on screen, which owns its document's text while it's open.
    weak var openWritingEditor: WritingEditorModel?
    /// Jobs feed decisions the server hasn't had yet, and what it last turned down.
    @Published private(set) var jobQueue: [JobDecisionOp] = []
    @Published var jobRefusals: [String] = []
    let jobStore: JobStore
    let emailStore: EmailStore
    private let jobSyncer: JobSync
    private let calendarOutbox: CalendarOutbox
    private let calendarSyncer: CalendarSyncer
    /// The fic reader's reading spans and last-read chapters, until uploaded.
    let ficActivity: FicActivityStore
    private let ficActivitySyncer: FicActivitySync
    /// What the last sync pass (or local change) touched: screens reload when
    /// it touches what they show, and keep their place.
    @Published private(set) var syncChanges = SyncChanges()
    /// A fix the server hasn't been told about yet.
    private var unsentFix: (latitude: Double, longitude: Double)?
    let store: CaptureStore
    /// The UI's connection: small writes a tap makes, and lookups too quick to
    /// be worth a hop. Lists and anything decoded in bulk go through `reader`.
    let replica: ReplicaStore
    /// Reads the replica off the main thread, on its own connection.
    let reader: ReplicaReader
    let drawings: DrawingStore
    let drawingPublications: DrawingPublicationStore
    /// The iPad's paginated notes canvases, blank or over a newspaper issue.
    let notebooks: NotebookStore
    let uploads: RecordingUploadStore
    let transfers: TransferStore
    /// Journal videos and Live Photos the system is uploading in the background.
    let backgroundUploads: BackgroundUploads
    let journalUploader: JournalBackgroundUploader
    private var uploaderReconciled = false
    let media: MediaStore
    /// Pictures inside fic chapters; the library worker fills it too.
    let ficImages: FicImageStore
    let daily: DailyStore
    let healthState: HealthStateStore
    @Published private(set) var healthStatus = HealthStateStore.Status()
    let recorder: Recorder
    private let watchReceiver: WatchReceiver
    private let syncer: CaptureSync
    private let dailySyncer: DailySync
    private let healthSyncer: HealthSync
    /// The background location trail behind the Journal's daily map.
    let trail: LocationTracker
    private let trailSyncer: TrailSync
    /// One upload at a time: two passes draining the same outbox would each
    /// drop the batch the other had already dropped.
    private var trailUploading = false
    private lazy var healthSource: HealthKitSource? = HealthKitSource.isAvailable ? HealthKitSource() : nil
    private let replicaSyncer: ReplicaSync
    private let libraryWorker: LibraryDownload
    private var token: String?
    private var syncingTask: Task<Bool, Never>?
    /// A local change waits a moment before syncing, so a burst of them is one pass.
    private var pendingRequest: Task<Void, Never>?
    /// A pass asked for while one was running: run once it's done.
    private var queuedMode: SyncMode?
    private var libraryTask: Task<Void, Never>?
    private var ficTask: Task<Void, Never>?
    /// One client per network setting, kept for as long as the server and the
    /// sign-in stay the same. Each pass used to build its own, and with it a
    /// new connection and TLS handshake every 30 seconds.
    private var apis: [Bool: JournalAPI] = [:]
    private var apisFor: (server: URL, token: String)?
    /// The server's sync capabilities, asked once rather than every pass.
    private var capabilities: SyncCapabilities?
    private var journalLoads = 0
    /// When the library may next be re-downloaded after its cursor expired.
    private var libraryRetryAt: Date?
    private static let libraryStaleKey = "libraryNeedsBootstrap"
    /// The bulk download yielded to an opened fic and picks up once the queue empties.
    private var resumeLibraryAfterFics = false
    /// Fics queued to fetch only the chapters after the ones on the device.
    /// If that leaves one short (a chapter came in earlier in the order), it
    /// goes once more from the start.
    private var ficTailOnly: Set<String> = []
    private var ficEstimate = TransferEstimate(started: Date())

    init(store: CaptureStore) throws {
        self.store = store
        uploads = try RecordingUploadStore(root: store.root.appendingPathComponent("recording-uploads", isDirectory: true))
        transfers = try TransferStore(root: store.root.appendingPathComponent("transfer-state", isDirectory: true))
        backgroundUploads = try BackgroundUploads(root: store.root.appendingPathComponent("background-uploads", isDirectory: true))
        journalUploader = JournalBackgroundUploader(ledger: backgroundUploads)
        drawings = try DrawingStore(root: store.root.appendingPathComponent("drawings", isDirectory: true))
        drawingPublications = try DrawingPublicationStore(root: store.root.appendingPathComponent("drawing-publications", isDirectory: true))
        notebooks = try NotebookStore(root: store.root.appendingPathComponent("notebooks", isDirectory: true))
        #if DEBUG
        try NewspaperFixture.seedIfAsked(notebooks)
        #endif
        replica = try ReplicaStore(url: store.root.appendingPathComponent("replica.sqlite"))
        reader = ReplicaReader(url: store.root.appendingPathComponent("replica.sqlite"))
        media = try MediaStore(root: store.root.appendingPathComponent("downloaded-media", isDirectory: true))
        ficImages = try FicImageStore(root: store.root.appendingPathComponent("fic-images", isDirectory: true))
        daily = try DailyStore(root: store.root.appendingPathComponent("daily", isDirectory: true))
        dailySyncer = DailySync(store: daily)
        healthState = try HealthStateStore(root: store.root.appendingPathComponent("apple-health", isDirectory: true))
        healthSyncer = HealthSync(store: healthState)
        let trailOutbox = try TrailOutbox(root: store.root.appendingPathComponent("location-trail", isDirectory: true))
        trail = LocationTracker(outbox: trailOutbox)
        trailSyncer = TrailSync(outbox: trailOutbox)
        workouts = try WorkoutStore(root: store.root.appendingPathComponent("workouts", isDirectory: true))
        workoutSyncer = WorkoutSync(store: workouts)
        activityOutbox = try ActivityStore(root: store.root.appendingPathComponent("activity-outbox", isDirectory: true))
        activitySyncer = ActivitySync(store: activityOutbox)
        chatRecordings = try ChatRecordingStore(root: store.root.appendingPathComponent("chat-recordings", isDirectory: true))
        chatRecordingSyncer = ChatRecordingSync(store: chatRecordings)
        todoRecordings = try TodoRecordingStore(root: store.root.appendingPathComponent("todo-recordings", isDirectory: true))
        todoRecordingSyncer = TodoRecordingSync(store: todoRecordings)
        todoOutbox = try TodoOutbox(root: store.root.appendingPathComponent("todo-outbox", isDirectory: true))
        todoSyncer = TodoSync(outbox: todoOutbox)
        widgetTodoOutbox = SharedSignIn.container().flatMap { try? TodoWidgetFiles.outbox(in: $0) }
        let fixture = WritingFixture.ifAsked()
        let writingRoot = store.root.appendingPathComponent(fixture == nil ? "writing" : "writing-fixture", isDirectory: true)
        try fixture?.prepare(root: writingRoot)
        writingStore = try WritingStore(root: writingRoot)
        try fixture?.seed(writingStore)
        writingSyncer = WritingSync(store: writingStore)
        writingClips = try WritingDictationStore(root: writingRoot.appendingPathComponent("clips", isDirectory: true))
        writingDictationSyncer = WritingDictationSync(clips: writingClips)
        writingPhotos = try WritingPhotoStore(root: writingRoot.appendingPathComponent("photos", isDirectory: true))
        writingTime = WritingTimeStore(file: writingRoot.appendingPathComponent("time.json"))
        jobStore = try JobStore(root: store.root.appendingPathComponent("jobs", isDirectory: true))
        emailStore = try EmailStore(root: store.root.appendingPathComponent("email", isDirectory: true))
        jobSyncer = JobSync(store: jobStore)
        calendarOutbox = try CalendarOutbox(root: store.root.appendingPathComponent("calendar-outbox", isDirectory: true))
        calendarSyncer = CalendarSyncer(outbox: calendarOutbox)
        try? calendarOutbox.sweepClips()
        ficActivity = try FicActivityStore(root: store.root.appendingPathComponent("fic-activity", isDirectory: true))
        ficActivitySyncer = FicActivitySync(store: ficActivity)
        // Shared with the share extension when the App Group is there.
        ficImports = try FicImportOutbox(root: SharedSignIn.importOutboxRoot()
            ?? store.root.appendingPathComponent("fic-imports", isDirectory: true))
        screenshots = try ScreenshotOutbox(root: SharedSignIn.screenshotsRoot()
            ?? store.root.appendingPathComponent("journal-screenshots", isDirectory: true))
        try chatRecordings.recoverInterrupted()
        recorder = Recorder(store: store)
        watchReceiver = try WatchReceiver(store: store, activity: activityOutbox)
        syncer = CaptureSync(store: store, uploads: uploads, transfers: transfers)
        syncer.backgroundUploads = backgroundUploads
        replicaSyncer = ReplicaSync(url: store.root.appendingPathComponent("replica.sqlite"))
        libraryWorker = LibraryDownload(replicaURL: store.root.appendingPathComponent("replica.sqlite"),
                                        mediaURL: media.root, imagesURL: ficImages.root)
        try store.recoverInterruptedRecordings()
        server = try store.server
        if let server { token = try SessionToken.read(server: server) }
        signedIn = token != nil
        // Signed in before the share extension existed: give it the session now.
        if let server, let token { SharedSignIn.save(server: server, token: token) } else { SharedSignIn.remove() }
        captures = try store.list()
        draft = try store.draft()
        entryDrafts = try store.entryDrafts()
        dailyLogs = try daily.list()
        healthStatus = healthState.status()
        workoutLogs = try workouts.list()
        chatRecordingQueue = try chatRecordings.list()
        todoRecordingQueue = try todoRecordings.list()
        todoQueue = try todoOutbox.list()
        jobQueue = try jobStore.pending()
        recentExercises = (try? JSONDecoder().decode([RecentExercise].self, from: Data(contentsOf: workoutCache("recent")))) ?? []
        recentWorkouts = (try? JSONDecoder().decode([WorkoutSession].self, from: Data(contentsOf: workoutCache("sessions")))) ?? []
        weather = try? JSONDecoder().decode(WeatherDay.self, from: Data(contentsOf: weatherCache))
        #if DEBUG
        try SleepWeekFixture.seedIfAsked(at: healthSleepCache)
        #endif
        sleepWeek = try? JSONDecoder().decode(SleepWeek.self, from: Data(contentsOf: healthSleepCache))
        loadPlaceCaches()
        pendingEdits = try replica.edits().filter { Self.feedCollections.contains($0.operation.collection) }
        Task { await reloadJournal(); await reloadCalendar() }
        refreshLibraryBytes()
        recorder.onChange = { [weak self] in
            self?.reloadCaptures()
            self?.requestSync()
        }
        recorder.onError = { [weak self] in self?.message = $0.localizedDescription }
        watchReceiver.onChange = { [weak self] in self?.reloadCaptures(); self?.reloadQueues(); self?.requestSync() }
        watchReceiver.onError = { [weak self] in self?.message = $0.localizedDescription }
        activitySwitch = ActivitySwitch.latest([ActivitySwitch.load(from: activityStateURL)] + ((try? activityOutbox.list()) ?? []))
        watchReceiver.onActivity = { [weak self] in self?.adoptActivity($0) }
        watchReceiver.onActivated = { [weak self] in self?.sendWatchGlance() }
        watchReceiver.activate()
        // A screenshot from the Shortcuts action lands here even with no editor open.
        NotebookSession.shared.store = notebooks
        location.onFix = { [weak self] fix in
            self?.unsentFix = (fix.coordinate.latitude, fix.coordinate.longitude)
            self?.requestSync()
        }
        trail.onPoints = { [weak self] in self?.uploadTrailIfDue() }
    }

    /// Points arrive mostly while the app is in the background, woken by a
    /// visit or a walk, where a full sync pass is far too much to start. So the
    /// trail uploads on its own, when enough has piled up or it's been a while;
    /// what's left is picked up by the next full pass.
    private func uploadTrailIfDue() {
        guard !trailUploading, let api = sharedAPI(cellular: allowCellular) else { return }
        let status = trail.status
        guard trail.pending >= 100 || status.lastAttempt.map({ Date().timeIntervalSince($0) > 10 * 60 }) ?? true
        else { return }
        Task { try? await syncTrail(using: api) }
    }

    private func syncTrail(using api: JournalAPI) async throws {
        guard !trailUploading, TrailSync.isDue(trail.outbox) else { return }
        trailUploading = true
        defer { trailUploading = false; trail.refreshStatus() }
        do {
            try await trailSyncer.run(using: api)
        } catch {
            // The server refusing or garbling a batch is shown in Settings and
            // doesn't fail the rest of the pass; being offline still does.
            if Task.isCancelled || error is CancellationError || error is URLError || error is HTTPFailure { throw error }
        }
    }

    var allowCellular: Bool {
        // Defaults to true, including before Settings has ever been opened.
        UserDefaults.standard.object(forKey: "allowCellularSync") as? Bool ?? true
    }

    var backgroundSyncEnabled: Bool {
        UserDefaults.standard.object(forKey: "backgroundSyncEnabled") as? Bool ?? true
    }

    /// Off until turned on in Settings: reading Health is a permission sheet
    /// the user should see because they asked for it, not on first launch.
    var healthSyncEnabled: Bool {
        UserDefaults.standard.bool(forKey: "healthSyncEnabled") && healthSource != nil
    }

    var healthAvailable: Bool { healthSource != nil }

    /// Asks for read access, then syncs. Returns false only when the question
    /// itself failed; a refusal is invisible to us and simply uploads nothing.
    func enableHealth() async -> Bool {
        guard let healthSource else { message = "Health data isn't available on this device."; return false }
        do {
            try await healthSource.requestAuthorization()
            UserDefaults.standard.set(true, forKey: "healthSyncEnabled")
            requestSync()
            return true
        } catch {
            message = error.localizedDescription
            return false
        }
    }

    func disableHealth() {
        UserDefaults.standard.set(false, forKey: "healthSyncEnabled")
        onBackgroundSyncNeeded?()
    }

    /// Re-reads all of Health from the beginning. Safe: the server upserts
    /// by HealthKit UUID, so nothing is stored twice.
    func resendAllHealth() {
        do { try healthState.reset() } catch { message = error.localizedDescription }
        healthStatus = healthState.status()
        requestSync(manual: true)
    }

    /// A Health problem on this device (HealthKit refusing a query) is shown
    /// in Settings and doesn't fail the rest of the pass; the server being
    /// unreachable or the pass being cancelled still does.
    private func syncHealth(using api: JournalAPI, force: Bool) async throws {
        guard healthSyncEnabled, let healthSource,
              force || HealthSync.isDue(healthState.status(), now: Date()) else { return }
        defer { healthStatus = healthState.status() }
        // Workout routes are a Health type added after many installs turned
        // Health on, so they need one more question -- asked only with the
        // app on screen, and only once the trail is on to put them in.
        if trail.enabled, UIApplication.shared.applicationState == .active, await healthSource.hasUnaskedTypes() {
            try? await healthSource.requestAuthorization()
        }
        do {
            // A Watch workout's route joins the location trail while the trail
            // is on; with it off, or routes not asked about yet, they stay
            // unread for when it is.
            let readsRoutes = trail.enabled ? await healthSource.routesAsked() : false
            try await healthSyncer.run(source: healthSource, transport: api, routes: readsRoutes ? trail.outbox : nil)
            trail.refreshStatus()
            uploadTrailIfDue()
            await refreshDaily(using: api)
            await refreshWorkouts(using: api)
            await refreshSleep(using: api)
        } catch {
            if Task.isCancelled || error is CancellationError || error is URLError || error is HTTPFailure { throw error }
        }
    }

    /// Everything, for the few places that changed more than they can name.
    func reload() {
        reloadCaptures()
        reloadQueues()
        Task { await reloadJournal(); await reloadCalendar() }
    }

    /// This device's captures and the composer's draft. Cheap: unchanged
    /// capture files aren't decoded again.
    func reloadCaptures() {
        do {
            captures = try store.list()
            draft = try store.draft()
            entryDrafts = try store.entryDrafts()
        } catch { message = error.localizedDescription }
    }

    /// The small outboxes: what is waiting to go up.
    func reloadQueues() {
        do {
            dailyLogs = try daily.list()
            workoutLogs = try workouts.list()
            chatRecordingQueue = try chatRecordings.list()
            todoRecordingQueue = try todoRecordings.list()
            todoQueue = try todoOutbox.list()
            jobQueue = try jobStore.pending()
        } catch { message = error.localizedDescription }
    }

    /// The journal feed's entries and meals, their attachments and media, and
    /// the edits waiting on them, read and decoded off the main thread. A newer
    /// load supersedes an older one still running (typing a search).
    func reloadJournal() async {
        journalLoads += 1
        let load = journalLoads, query = journalQuery, limit = journalLimit, collections = Self.feedCollections
        do {
            let feed = try await reader.read { store in
                let records = try store.newestRecords(collection: "journal_entries", query: query, limit: limit)
                let meals = try store.newestRecords(collection: "food_entries", query: query, limit: limit)
                let purchases = try store.newestRecords(collection: "spending_logs", query: query, limit: limit)
                // Titles only, in two queries for the whole page: a chapter's
                // record carries its text, and this runs on every keystroke.
                let refs = records.map { ($0.id, FicCommentaryRef.refs(in: $0.data)) }.filter { !$0.1.isEmpty }
                let all = refs.flatMap(\.1)
                let ficTitles = (try? store.titles(collection: "fics", ids: all.map(\.ficID))) ?? [:]
                let chapterTitles = (try? store.titles(collection: "fic_chapters", ids: all.compactMap(\.chapterID))) ?? [:]
                var labels: [String: [String]] = [:]
                for (id, entryRefs) in refs {
                    let found = FicCommentaryRef.labels(for: entryRefs, ficTitles: ficTitles, chapterTitles: chapterTitles)
                    if !found.isEmpty { labels[id] = found }
                }
                return JournalFeedRead(
                    ficLabels: labels,
                    records: records, count: try store.count(collection: "journal_entries", query: query),
                    attachments: try store.relatedRecords(collection: "journal_attachments", field: "entryId", values: records.map(\.id)),
                    meals: meals,
                    mealMedia: try store.relatedRecords(collection: "food_media", field: "entryId", values: meals.map(\.id)),
                    purchases: purchases,
                    purchaseMedia: try store.relatedRecords(collection: "spending_media", field: "entryId",
                                                            values: purchases.map(\.id)),
                    edits: try store.edits().filter { collections.contains($0.operation.collection) })
            }
            guard load == journalLoads else { return }
            journalRecords = feed.records
            journalFicLabels = feed.ficLabels
            journalCount = feed.count
            journalAttachments = JournalAttachmentItem.grouped(feed.attachments)
            foodRecords = feed.meals
            foodMedia = JournalAttachmentItem.groupedFood(feed.mealMedia)
            spendingRecords = feed.purchases
            spendingMedia = JournalAttachmentItem.groupedSpending(feed.purchaseMedia)
            pendingEdits = feed.edits
            placeJournalOccurrences()
        } catch { message = error.localizedDescription }
    }

    /// The collections whose saved edits the Journal feed lists.
    static let feedCollections: Set<String> = ["journal_entries", "food_entries", "spending_logs"]

    /// What a sync pass has to touch for the Journal feed to read again.
    static let feedScope = Set(["journal_entries", "journal_attachments"] + FoodSync.collections + SpendingSync.collections)

    /// The categorised calendar occurrences around the days the feed covers,
    /// for its borders. A search shows matches, not a day, so it has none, as
    /// on the web.
    private func placeJournalOccurrences() {
        let times = journalRecords.compactMap { JournalTimestamp.parse($0.data?["createdAt"]?.string) }
            + captures.map(\.createdAt)
        guard journalQuery.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              let range = JournalEventGroups.dayRange(times) else {
            journalOccurrences = []
            return
        }
        journalOccurrences = CalendarExpansion.expand(calendarEvents, exceptions: calendarExceptions,
                                                      start: range.start, end: range.end)
            .filter { !$0.event.categoryTags.isEmpty }
    }

    /// Every series and exception, not a page: a series anchored years ago
    /// still occurs today. Decoded off the main thread.
    func reloadCalendar() async {
        do {
            let (events, exceptions) = try await reader.read { store in
                (try store.records(collection: "calendar_events", limit: 100_000).compactMap(CalendarEvent.init(record:)),
                 try store.records(collection: "calendar_event_exceptions", limit: 100_000).compactMap(CalendarException.init(record:)))
            }
            let pending = try calendarOutbox.list()
            let overlay = CalendarOverlay(events: events, exceptions: exceptions, pending: pending)
            calendarEvents = overlay.events
            calendarExceptions = overlay.exceptions
            pendingCalendarIDs = overlay.pendingIDs
            sleepDays = CalendarSleep.overlay(sleepCache, pending: pending)
            placeJournalOccurrences()
        } catch { message = error.localizedDescription }
    }

    /// The server derives wake and sleep from the day's activity, so they are
    /// fetched rather than replicated, and kept here for the days already seen.
    private var sleepCacheURL: URL { calendarOutbox.root.appendingPathComponent("sleep.json") }
    private var sleepCache: [String: SleepDay] {
        (try? JSONDecoder().decode([String: SleepDay].self, from: Data(contentsOf: sleepCacheURL))) ?? [:]
    }

    /// Asks the server for a day's wake and sleep; offline, the cached answer stands.
    func refreshSleep(_ day: String) async {
        guard let api = chatAPI(), let fetched = try? await api.sleep(day: day) else { return }
        var cache = sleepCache
        cache[day] = fetched
        // A couple of months of days is plenty to page back through offline.
        for stale in cache.keys.sorted().dropLast(60) { cache[stale] = nil }
        try? JSONEncoder().encode(cache).write(to: sleepCacheURL, options: .atomic)
        await reloadCalendar()
    }

    private var readingCacheURL: URL { calendarOutbox.root.appendingPathComponent("reading.json") }

    /// Asks the server for a day's reading; offline, the cached answer stands.
    func refreshReading(_ day: String) async {
        if readingDays.isEmpty {
            readingDays = (try? JSONDecoder().decode([String: [CalendarReadingSpan]].self,
                                                     from: Data(contentsOf: readingCacheURL))) ?? [:]
        }
        #if DEBUG
        if let seeded = CalendarReadingFixture.spans(day: day) { readingDays[day] = seeded; return }
        #endif
        guard let api = chatAPI(), let fetched = try? await api.reading(day: day) else { return }
        var cache = readingDays
        cache[day] = fetched
        for stale in cache.keys.sorted().dropLast(60) { cache[stale] = nil }
        readingDays = cache
        try? JSONEncoder().encode(cache).write(to: readingCacheURL, options: .atomic)
    }

    // MARK: Work / leisure / mix

    /// The last known state, kept on disk so the Capture button and the
    /// Watch's glance survive a relaunch with no server. Beside the outbox,
    /// never in the capture store's own folder: every .json there is read as
    /// a capture, and one that isn't stops the app opening.
    private var activityStateURL: URL {
        activityOutbox.root.deletingLastPathComponent().appendingPathComponent("activity-state", isDirectory: true)
            .appendingPathComponent("current.json")
    }

    /// Switches to `state` from the Capture tab: queued for the server and
    /// told to the Watch. Choosing the state already on is not a switch.
    func switchActivity(_ state: ActivityState) {
        guard state != activitySwitch?.state else { return }
        let change = ActivitySwitch(state: state, source: .phone)
        do { try activityOutbox.save(change) } catch { message = error.localizedDescription; return }
        adoptActivity(change)
        requestSync()
    }

    /// A switch from here, the Watch or the server: shown if it is the newest.
    func adoptActivity(_ change: ActivitySwitch) {
        guard let latest = ActivitySwitch.latest([activitySwitch, change]), latest != activitySwitch else { return }
        activitySwitch = latest
        try? FileManager.default.createDirectory(at: activityStateURL.deletingLastPathComponent(),
                                                 withIntermediateDirectories: true)
        try? latest.save(to: activityStateURL)
        sendWatchGlance()
        // Today's rail moves with the switch; the next fetch replaces this.
        Task { await refreshActivity(DayKey.of(Date())) }
    }

    private func refreshActivityState(using api: JournalAPI) async {
        if let server = try? await api.currentActivity() { adoptActivity(server) }
    }

    /// The Todo model's habit rows for today, whenever it publishes them to
    /// the Home Screen widgets; the Watch's glance carries their count.
    func publishHabitsToWatch(_ rows: [HabitWidgetRow], day: String) {
        if let current = watchHabits, current.day == day, current.rows == rows { return }
        watchHabits = (day, rows)
        sendWatchGlance()
    }

    /// The state and habit counts, as the Watch's complications read them.
    func sendWatchGlance() {
        var glance = WatchGlance(state: activitySwitch)
        if let habits = watchHabits { glance = .habits(habits.rows, day: habits.day, state: activitySwitch) }
        watchReceiver.send(glance)
    }

    private var activityCacheURL: URL { calendarOutbox.root.appendingPathComponent("activity.json") }

    /// Asks the server for a day's activity rail; offline, the cached answer stands.
    func refreshActivity(_ day: String) async {
        if activityDays.isEmpty {
            activityDays = (try? JSONDecoder().decode([String: [CalendarActivitySpan]].self,
                                                      from: Data(contentsOf: activityCacheURL))) ?? [:]
        }
        #if DEBUG
        if let seeded = CalendarReadingFixture.activity(day: day) { activityDays[day] = seeded; return }
        #endif
        guard let api = chatAPI(), let fetched = try? await api.activity(day: day) else { return }
        var cache = activityDays
        cache[day] = fetched
        for stale in cache.keys.sorted().dropLast(60) { cache[stale] = nil }
        activityDays = cache
        try? JSONEncoder().encode(cache).write(to: activityCacheURL, options: .atomic)
    }

    private func refreshLibraryBytes() {
        Task {
            do {
                libraryBytes = try await libraryWorker.usedBytes()
                libraryTextBytes = try await libraryWorker.textBytes()
            }
            catch { message = error.localizedDescription }
        }
    }

    func saveText(_ text: String) -> Bool {
        do {
            try store.save(Capture(text: text.trimmingCharacters(in: .whitespacesAndNewlines)))
            reloadCaptures()
            requestSync()
            return true
        } catch { message = error.localizedDescription; return false }
    }

    /// Typed reading commentary: a journal entry linked to the chapter, as
    /// the desktop reader's Commentary panel saves it.
    func saveCommentary(_ text: String, ficID: String, chapterID: String) -> Bool {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return false }
        do {
            try store.save(Capture(text: trimmed, ficID: ficID, chapterID: chapterID))
            reloadCaptures()
            requestSync()
            return true
        } catch { message = error.localizedDescription; return false }
    }

    /// Spoken commentary: stopping the recording is the save, as with the
    /// desktop reader's microphone; the transcript arrives on the entry later.
    func startCommentaryRecording(ficID: String, chapterID: String) async {
        await recorder.start(mode: .transcribe, ficID: ficID, chapterID: chapterID)
    }

    /// Queue reading activity. Nothing here is worth an alert: losing a
    /// heartbeat costs a minute of reading time, never what was read.
    func queueReading(_ item: FicActivity, sync: Bool = false) {
        do { try ficActivity.enqueue(item) } catch { return }
        if sync { requestSync() }
    }

    #if DEBUG
    /// The journal fixture's new entry, landing as a sync would land it.
    func fixtureArrival() {
        guard let page = try? JournalFixture.arrivalPage() else { return }
        let changed = (try? replica.apply(page, startingBootstrap: false)) ?? []
        syncChanges = SyncChanges(collections: changed, full: false, token: syncChanges.token + 1)
        Task { await reloadJournal() }
    }
    #endif

    /// Only an actual change of search reloads: the feed calls this each time
    /// it appears, and sync keeps the list current otherwise.
    func searchJournal(_ query: String) {
        guard journalQuery != query else { return }
        journalLimit = 200
        journalQuery = query
        Task { await reloadJournal() }
    }

    func loadMoreJournal() {
        journalLimit += 200
        Task { await reloadJournal() }
    }

    /// Save entry: the typed text, its links and everything staged become one
    /// capture. A recording still running is stopped into the draft first.
    /// Synchronous on purpose: the composer's words are read the moment Save
    /// is tapped, so an async hop would let a last keystroke land after them.
    /// With notes in the draft a journal entry goes through `saveEntryWithNotes`.
    /// `autoFile` lets the server move it to the food log or the ledger.
    func saveEntry(_ text: String, linkURLs: [String], kind: CaptureKind = .journal,
                   autoFile: Bool = false) -> Bool {
        if recorder.activeID != nil { recorder.stop() }
        // A meal leaves the notes in the draft.
        return commitComposer(text, linkURLs: linkURLs, kind: kind, notebook: nil, pages: [],
                              autoFile: autoFile)
    }

    /// Save entry with the draft's notes: their pages are rendered from what
    /// is saved on the device (Back checkpoints them on the way out) and filed
    /// with everything else as one entry.
    func saveEntryWithNotes(_ text: String, linkURLs: [String], notebook: Notebook) async -> Bool {
        if recorder.activeID != nil { recorder.stop() }
        // The editor left with Back may still be saving; it has the pages.
        let pages = NotebookEditorModel.open(store: notebooks, notebook: notebook)
        guard pages.loaded else {
            message = pages.error ?? "Couldn't open the notes for this entry."
            return false
        }
        return commitComposer(text, linkURLs: linkURLs, kind: .journal, notebook: notebook,
                              pages: await pages.renderForSave())
    }

    /// Save from inside the draft's notebook: the composer's words and links,
    /// read from where the composer keeps them, filed with these pages, and
    /// cleared from the composer as its own Save entry clears them.
    func saveComposerDraft(notebook: Notebook, pages: [(data: Data, name: String)]) -> Notebook? {
        if recorder.activeID != nil { recorder.stop() }
        let defaults = UserDefaults.standard
        let text = defaults.string(forKey: Self.draftTextKey) ?? ""
        var links = (defaults.string(forKey: Self.draftLinksKey) ?? "").split(separator: "\n").map(String.init)
        let typed = (defaults.string(forKey: Self.draftURLKey) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        if !typed.isEmpty {
            do {
                let link = try JournalLink.canonical(typed)
                if !links.contains(link) { links.append(link) }
            } catch { message = error.localizedDescription; return nil }
        }
        guard commitComposer(text, linkURLs: links, kind: .journal, notebook: notebook, pages: pages) else { return nil }
        for key in [Self.draftTextKey, Self.draftLinksKey, Self.draftURLKey] { defaults.removeObject(forKey: key) }
        return try? notebooks.notebook(notebook.id)
    }

    private func commitComposer(_ text: String, linkURLs: [String], kind: CaptureKind, notebook: Notebook?,
                                pages: [(data: Data, name: String)], autoFile: Bool = false) -> Bool {
        var links = linkURLs
        // The notes' own video goes with them.
        if let video = notebook?.youtubeURL, !links.contains(video) { links.append(video) }
        do {
            // Read from the store, not the copy passed in: the switch may have
            // been flipped in the editor since the composer last looked.
            let forReview = notebook.map { (try? notebooks.notebook($0.id))?.isForReview ?? $0.isForReview } ?? false
            let capture = try store.commitDraft(text: text, linkURLs: links, kind: kind, images: pages,
                                                forReview: forReview, autoFile: autoFile,
                                                location: location.recent)
            if let notebook {
                do { try notebooks.markSaved(notebook.id, captureID: capture.id) }
                catch { message = "Saved. The notes stay in Draw: \(error.localizedDescription)" }
            }
            reloadCaptures(); requestSync(); return true
        } catch { message = error.localizedDescription; reloadCaptures(); return false }
    }

    // MARK: Draft notebook

    /// The notebook drawn for the composer's entry, while it is still
    /// waiting to be filed.
    var draftNotebook: Notebook? {
        guard let id = draft.notebookID, let notebook = try? notebooks.notebook(id),
              notebook.savedCaptureIDs.isEmpty else { return nil }
        return notebook
    }

    func isDraftNotebook(_ notebook: Notebook) -> Bool { draft.notebookID == notebook.id }

    /// Whether the composer holds anything besides its notes.
    var composerHasContent: Bool {
        let defaults = UserDefaults.standard
        return [Self.draftTextKey, Self.draftLinksKey, Self.draftURLKey].contains {
            !(defaults.string(forKey: $0) ?? "").trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        } || !draft.isEmpty
    }

    /// Notes: the draft's notebook, so leaving it and coming back finds every
    /// page still there; a new one only when the draft has none.
    func openDraftNotes() -> Notebook? {
        if let existing = draftNotebook { return existing }
        do {
            let notebook = try notebooks.create()
            try store.setDraftNotebook(notebook.id)
            reloadCaptures()
            return notebook
        } catch { message = error.localizedDescription; reloadCaptures(); return nil }
    }

    /// Takes the notes out of this entry. The notebook stays in Draw.
    func detachDraftNotebook() {
        do { try store.setDraftNotebook(nil) } catch { message = error.localizedDescription }
        reloadCaptures()
    }

    /// Discard on the composer: its staged clips, photos and files, bytes
    /// included. The composer clears its own text and links.
    func discardComposerDraft() -> Bool {
        do { try store.discardDraft(for: nil); reloadCaptures(); return true }
        catch { message = error.localizedDescription; reloadCaptures(); return false }
    }

    /// Where the composer keeps its YouTube links, one per line.
    static let draftLinksKey = "youtubeDraftLinks"
    /// Where the composer keeps its words, and a link typed but not yet added.
    static let draftTextKey = "journalDraft"
    static let draftURLKey = "youtubeDraftURL"

    /// YouTube links shared from other apps wait in the App Group (the share
    /// extension cannot reach this app's storage); on the way in they join the
    /// composer's draft, after anything already there.
    func takeSharedLinks() {
        guard let root = SharedSignIn.sharedLinksRoot() else { return }
        do {
            let inbox = try SharedLinkInbox(root: root)
            let shared = try inbox.list()
            guard !shared.isEmpty else { return }
            let defaults = UserDefaults.standard
            // Into the draft before out of the inbox, so a crash between repeats rather than loses.
            defaults.set(DraftLinks.merge(defaults.string(forKey: Self.draftLinksKey) ?? "", shared.map(\.url)),
                         forKey: Self.draftLinksKey)
            try inbox.remove(shared)
        } catch { message = error.localizedDescription }
    }

    // MARK: Notebooks

    /// Files a notebook's rendered pages, plus its one video, as a journal
    /// entry. The composer's draft is left alone. A newspaper filed before
    /// replaces its earlier entry, so the day ends with one holding every
    /// page written on.
    func saveNotebook(_ notebook: Notebook, text: String, pages: [(data: Data, name: String)]) -> Notebook? {
        do {
            let capture = try store.commitImages(text: text, linkURLs: notebook.youtubeURL.map { [$0] } ?? [],
                                                 images: pages,
                                                 replaces: notebook.newspaperDate == nil ? [] : notebook.savedCaptureIDs,
                                                 forReview: notebook.isForReview,
                                                 location: location.recent)
            let saved = try notebooks.markSaved(notebook.id, captureID: capture.id)
            reloadCaptures(); requestSync()
            return saved
        } catch { message = error.localizedDescription; reloadCaptures(); return nil }
    }

    /// The issues the server has archived: asked fresh when signed in, and
    /// otherwise read from the replica, which carries them once the library
    /// has been downloaded.
    func newspaperIssues() async -> [NewspaperIssue] {
        if let api = chatAPI(), let issues = try? await api.newspaperIssues() { return issues }
        return ((try? replica.records(collection: "newspaper_issues", limit: 400)) ?? [])
            .compactMap { NewspaperIssue(record: $0.data) }
    }

    /// Opens a notebook over `issue`: the one already made for it, filed or
    /// not, or a new one once its PDF has downloaded. Nil (with a message) offline.
    func openNewspaper(_ issue: NewspaperIssue) async -> Notebook? {
        do {
            if let existing = try notebooks.newspaper(date: issue.date) { markOpened(issue); return existing }
            guard let api = chatAPI() else {
                message = "Connect to your server to download this newspaper. Once downloaded it stays on this iPad."
                return nil
            }
            let scratch = FileManager.default.temporaryDirectory.appendingPathComponent("newspaper-downloads", isDirectory: true)
            let pdf = try await api.downloadIssuePDF(date: issue.date, into: scratch)
            defer { try? FileManager.default.removeItem(at: pdf) }
            let notebook = try notebooks.createNewspaper(date: issue.date, pdf: pdf, pageCount: issue.pageCount)
            markOpened(issue)
            return notebook
        } catch { message = error.localizedDescription; return nil }
    }

    /// Queues today's issue on the server and waits for it to be archived,
    /// checking every few seconds. Nil (with a message) offline, on a refusal,
    /// or if it hasn't landed after a few minutes — the download carries on.
    func downloadNewspaper(date: String) async -> NewspaperIssue? {
        guard let api = chatAPI() else {
            message = "Connect to your server to download today's paper."
            return nil
        }
        do { try await api.downloadIssue(date: date) } catch { message = error.localizedDescription; return nil }
        for _ in 0..<36 {
            if let issue = try? await api.newspaperIssues().first(where: { $0.date == date }) { return issue }
            try? await Task.sleep(for: .seconds(5))
            if Task.isCancelled { return nil }
        }
        message = "Today's paper (\(date)) is still downloading. Try again in a bit."
        return nil
    }

    private func markOpened(_ issue: NewspaperIssue) {
        guard let api = chatAPI() else { return }
        Task { try? await api.markIssueOpened(date: issue.date) }
    }

    // MARK: Workout

    /// Checks and queues one line. Returns the exercise it was read as, which
    /// becomes the selection for the next bare "20, 10", or nil if refused.
    func logWorkout(_ text: String, selected: String?) -> WorkoutEntry? {
        do {
            let (_, entry) = try workouts.log(text, selected: selected)
            reloadQueues(); requestSync(); return entry
        } catch { message = error.localizedDescription; return nil }
    }

    func discard(_ item: WorkoutLog) {
        do { try workouts.remove(item) } catch { message = error.localizedDescription }
        reloadQueues()
    }

    /// "Rate / location" needs the server; it is not queued.
    func updateWorkout(_ id: String, location: String?, intensity: Int?) async -> Bool {
        guard let api = chatAPI() else { message = "Connect to your server to rate a workout."; return false }
        do {
            try await api.updateWorkout(id, location: location, intensity: intensity)
            await refreshWorkouts(using: api)
            return true
        } catch { message = error.localizedDescription; return false }
    }

    // MARK: Chat

    /// The shared client for every screen's calls, which all need the server.
    func chatAPI() -> JournalAPI? { sharedAPI(cellular: allowCellular) }

    /// The long-lived client for this network setting: the cellular preference
    /// for ordinary calls, Wi-Fi only for the library, always for an opened fic.
    /// Rebuilt only when the server or the sign-in changes.
    private func sharedAPI(cellular: Bool) -> JournalAPI? {
        guard signedIn, let server, let token else { return nil }
        if apisFor?.server != server || apisFor?.token != token {
            apis = [:]
            apisFor = (server, token)
            capabilities = nil
        }
        if let api = apis[cellular] { return api }
        guard let api = try? JournalAPI(server: server, token: token, allowCellular: cellular, uploads: uploads) else { return nil }
        api.background = (backgroundUploads, journalUploader)
        apis[cellular] = api
        return api
    }

    // MARK: What an event was made from

    /// The replica's copy of an entry and its photos; nil until it has synced.
    func eventSource(entryID: String) -> (record: SyncChange, photos: [JournalAttachmentItem])? {
        guard let record = try? replica.record(collection: "journal_entries", id: entryID),
              !record.deleted else { return nil }
        let rows = (try? replica.relatedRecords(collection: "journal_attachments", field: "entryId",
                                                value: entryID)) ?? []
        let photos = (JournalAttachmentItem.grouped(rows)[entryID] ?? []).filter { $0.media == .image }
        return (record, photos)
    }

    /// The day's card if the feed has it; otherwise enough of one to open the map.
    func locationDay(_ date: String) -> LocationDay {
        locationDays.first { $0.date == date }
            ?? LocationDay(date: date, archivedAt: "", pointCount: 0, placeCount: 0, entryCount: 0, imageUrl: "")
    }

    // MARK: Journal media

    /// Attachments fetched to be shown in the feed. Caches, so iOS may take the
    /// space back; a library download's copy is the one meant to last.
    private var journalMediaRoot: URL {
        FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("journal-media", isDirectory: true)
    }
    private var journalMediaFetches: [String: Task<URL?, Never>] = [:]

    /// A file on this device for an attachment, or its poster: the library
    /// download's copy if there is one, or else one fetched now and kept. Nil
    /// offline when nothing is saved yet.
    func journalMediaFile(_ item: JournalAttachmentItem, thumbnail: Bool = false) async -> URL? {
        // A WebM clip downloaded with the library is the original, which the
        // phone cannot play; the server's AAC copy is fetched instead.
        // A meal's media has no converted copy to ask for.
        let playable = !thumbnail && item.media == .audio && !item.phonePlayable
            && item.collection != "food_media" && item.collection != "spending_media"
        // A library copy of a rotated photo may predate the rotation, so it is
        // only the offline fallback for one.
        var saved: URL?
        if !thumbnail, !playable { saved = try? media.downloaded(collection: item.collection, id: item.id) }
        if item.imageVersion == 0, let saved { return saved }
        let name = item.cacheName + (thumbnail ? ".poster" : playable ? ".m4a" : "")
        let file = journalMediaRoot.appendingPathComponent(name)
        if FileManager.default.fileExists(atPath: file.path) { return file }
        if let running = journalMediaFetches[name] { return await running.value }
        guard let api = chatAPI() else { return saved }
        let fetch = Task<URL?, Never> {
            do {
                try await api.downloadAttachment(item, thumbnail: thumbnail, playable: playable, to: file)
                return file
            } catch { return nil }
        }
        journalMediaFetches[name] = fetch
        defer { journalMediaFetches[name] = nil }
        return await fetch.value ?? saved
    }

    /// A Live Photo's clip on this device, fetched once and kept with the
    /// other feed media. Nil offline when it was never fetched.
    func journalMotionFile(_ item: JournalAttachmentItem) async -> URL? {
        guard item.isLivePhoto, item.collection == "journal_attachments" else { return nil }
        let name = item.id + ".motion.mov"
        let file = journalMediaRoot.appendingPathComponent(name)
        if FileManager.default.fileExists(atPath: file.path) { return file }
        if let running = journalMediaFetches[name] { return await running.value }
        guard let api = chatAPI() else { return nil }
        let fetch = Task<URL?, Never> {
            do {
                try await api.downloadJournalMotion(item.id, to: file)
                return file
            } catch { return nil }
        }
        journalMediaFetches[name] = fetch
        defer { journalMediaFetches[name] = nil }
        return await fetch.value
    }

    /// Something to play an audio or video attachment with. Audio and short
    /// videos come from a file on this device; a video with none, such as the
    /// archived copy of a YouTube video, streams from the server.
    func journalPlayer(_ item: JournalAttachmentItem) async -> AVPlayer? {
        // The saved files have no extension, so the type is said outright.
        func player(_ url: URL, mime: String, options: [String: Any] = [:]) -> AVPlayer {
            var options = options
            if !mime.isEmpty { options[AVURLAssetOverrideMIMETypeKey] = mime }
            return AVPlayer(playerItem: AVPlayerItem(asset: AVURLAsset(url: url, options: options)))
        }
        if item.media == .audio {
            guard let file = await journalMediaFile(item) else { return nil }
            return player(file, mime: item.playerMIME)
        }
        if item.media == .video, let saved = try? media.downloaded(collection: item.collection, id: item.id) {
            return player(saved, mime: item.mime)
        }
        guard signedIn, let server, let token, let api = chatAPI(),
              let url = try? api.attachmentURL(item),
              let cookie = HTTPCookie(properties: [.name: "lunaschal_token", .value: token,
                                                   .domain: server.host ?? "", .path: "/"]) else { return nil }
        return player(url, mime: item.playerMIME,
                      options: [AVURLAssetHTTPCookiesKey: [cookie]])
    }

    /// A month's timelapse, streamed from the server with the session cookie,
    /// as an archived YouTube video is.
    func timelapsePlayer(_ timelapse: MonthTimelapse) -> AVPlayer? {
        guard signedIn, let server, let token, let api = chatAPI(),
              let url = try? api.timelapseVideoURL(timelapse),
              let cookie = HTTPCookie(properties: [.name: "lunaschal_token", .value: token,
                                                   .domain: server.host ?? "", .path: "/"]) else { return nil }
        let asset = AVURLAsset(url: url, options: [AVURLAssetHTTPCookiesKey: [cookie],
                                                   AVURLAssetOverrideMIMETypeKey: "video/mp4"])
        return AVPlayer(playerItem: AVPlayerItem(asset: asset))
    }

    /// Asks the server to try a shared page (or video) again, then syncs so
    /// the card shows it waiting. Needs the server; there is nothing to queue.
    func retryLink(_ item: JournalAttachmentItem) async -> Bool {
        guard let api = chatAPI() else {
            message = "Sign in to your server to retry."
            return false
        }
        do {
            try await api.retryAttachmentImport(item.id)
            syncOnForeground()
            return true
        } catch {
            message = error.localizedDescription
            return false
        }
    }

    /// Puts back a photo the server rotated by itself. Needs the server.
    /// Returns why it could not, for the viewer to show over itself; nil when done.
    func undoRotation(_ item: JournalAttachmentItem) async -> String? {
        guard signedIn, let api = chatAPI() else { return "Sign in to your server to undo." }
        do {
            try await api.undoRotation(item)
            syncOnForeground()
            return nil
        } catch {
            return error.localizedDescription
        }
    }

    /// Queues a Todo tab change and starts sending it.
    func queueTodo(_ change: TodoChange) {
        do {
            try todoOutbox.append(change)
            todoQueue = try todoOutbox.list()
        } catch { message = error.localizedDescription; return }
        requestSync()
    }

    /// Moves the widgets' leftover ticks into the app's queue, behind what
    /// is already there. Skipped while the widget is sending them itself.
    func takeWidgetTodos() async {
        guard let widget = widgetTodoOutbox else { return }
        do {
            try await widget.whileSending {
                for op in try widget.drain() { try todoOutbox.append(op) }
            }
            todoQueue = try todoOutbox.list()
        } catch { message = error.localizedDescription }
    }

    /// A to-do change the server can't take right now waits for the next
    /// pass without holding up the uploads after it.
    @discardableResult
    private func sendTodoChanges(using api: JournalAPI) async throws -> Bool {
        await takeWidgetTodos()
        guard !todoQueue.isEmpty || !((try? todoOutbox.list()) ?? []).isEmpty else { return false }
        do {
            todoRefusals += try await todoSyncer.run(using: api)
        } catch {
            if Task.isCancelled || error is CancellationError || (error as? URLError)?.code == .cancelled { throw error }
            if (error as? URLError) != nil { throw error }
        }
        todoQueue = (try? todoOutbox.list()) ?? todoQueue
        return true
    }

    /// Drafts and spoken clips go up and changed books come down. Everything
    /// stays on disk if this fails, so it waits for the next pass without
    /// holding up the uploads after it.
    @discardableResult
    private func sendWriting(using api: JournalAPI, pull: Bool = true) async throws -> Bool {
        var failure: Error?
        do {
            writingRefusals += try await writingSyncer.push(using: api)
            let refused = try await writingDictationSyncer.run(using: api) { [weak self] clip, text in
                try self?.deliverDictation(clip, text)
            }
            writingRefusals += refused
            writingRefusals += try await writingSyncer.push(using: api)
            writingRefusals += try await writingPhotos.push(using: api)
            try await writingTime.push(using: api)
            if pull { try await writingSyncer.pull(using: api) }
        } catch {
            if Task.isCancelled || error is CancellationError || (error as? URLError)?.code == .cancelled { throw error }
            failure = error
        }
        writingTick += 1
        if let failure, failure is URLError { throw failure }
        return failure == nil
    }

    /// Sends what is waiting now, rather than at the next pass. False when the
    /// server couldn't be reached, and the text simply stays on the phone.
    @discardableResult
    func pushWriting(pull: Bool = false) async -> Bool {
        openWritingEditor?.persist()
        guard let api = chatAPI() else { return false }
        return (try? await sendWriting(using: api, pull: pull)) ?? false
    }

    /// A clip's words go to the open editor, which owns that text, or else into
    /// the document's draft. A document that has since gone gets a note, because
    /// the audio is about to be deleted.
    private func deliverDictation(_ clip: WritingClip, _ text: String) throws {
        if let editor = openWritingEditor, editor.key == clip.key {
            try editor.insertDictation(clip, text)
            return
        }
        guard let document = writingStore.document(clip.key, project: clip.projectId) else {
            try writingStore.create(.note, project: clip.projectId, title: "Dictated text", content: text)
            return
        }
        let insertion = clip.anchor.inserting(text, into: document.content)
        try writingStore.edit(clip.key, project: clip.projectId, content: insertion.text)
        try writingClips.shift(clip.key, location: insertion.location, removed: 0,
                               inserted: insertion.inserted.utf16.count)
    }

    /// Links shared or typed while the server was out of reach. One the server
    /// refuses is reported once and dropped; a server error waits for the next
    /// pass without holding up the uploads after it.
    private func sendFicImports(using api: JournalAPI) async throws {
        guard !((try? ficImports.list()) ?? []).isEmpty else { return }
        do {
            let outcome = try await FicImportSync(outbox: ficImports).run(using: api)
            if !outcome.refused.isEmpty {
                message = "The server couldn’t import:\n" + outcome.refused.joined(separator: "\n")
            }
        } catch {
            if Task.isCancelled || error is CancellationError || error is URLError { throw error }
            // The session ended: the same as any other route saying so.
            if let failure = error as? FicServerFailure, [401, 403].contains(failure.status) {
                signedIn = false
                throw failure
            }
        }
    }

    /// Imports the fic `text` links to, from Settings. The server does the
    /// work; out of reach, the link waits and goes with the next sync.
    @discardableResult
    func importFic(_ text: String) async -> Bool {
        guard let link = FicImportLink.find(in: text) else {
            message = "That isn’t a link to a fic. Supported: \(FicImportLink.siteNames.joined(separator: ", "))."
            return false
        }
        guard let api = chatAPI() else { message = "Sign in to import fics."; return false }
        importingFic = true
        defer { importingFic = false }
        do {
            message = try await api.importFic(link.url).summary(site: link.site)
            requestSync()
            return true
        } catch let error as URLError where error.isUnreachable {
            do {
                try ficImports.append(link)
                message = "The server can’t be reached, so the \(link.site) link is saved. It’s imported with the next sync."
                return true
            } catch { message = error.localizedDescription; return false }
        } catch { message = error.localizedDescription; return false }
    }

    /// Queues a Queue or Dismiss from the jobs feed and starts sending it.
    @discardableResult
    func decideJob(_ job: FeedJob, _ decision: JobDecision) -> JobDecisionOp? {
        let op: JobDecisionOp
        do {
            op = try jobStore.decide(job, decision)
            jobQueue = try jobStore.pending()
        } catch { message = error.localizedDescription; return nil }
        requestSync()
        return op
    }

    /// Keeps the monthly profile reminder in step with edits made anywhere —
    /// the desktop included — without opening Jobs: a full pass reads the
    /// profile and moves the scheduled notification to match.
    private func refreshJobProfileReminder(using api: JournalAPI) async {
        guard JobProfileReminders.enabled, let profile = try? await api.jobProfile() else { return }
        try? jobStore.saveProfile(profile)
        // Not knowing whether the search is paused is not "not paused":
        // rescheduling on a guess could bring the reminder back mid-pause.
        // Whatever is scheduled stays until a pass that can read both.
        guard let paused = try? await api.jobsPaused() else { return }
        await JobProfileReminders.reschedule(profile: profile, paused: paused)
    }

    /// Like a to-do change, a decision the server can't take right now waits
    /// for the next pass without holding up the uploads after it.
    private func sendJobDecisions(using api: JournalAPI) async throws {
        guard !((try? jobStore.pending()) ?? []).isEmpty else { return }
        do {
            jobRefusals += try await jobSyncer.run(using: api)
        } catch {
            if Task.isCancelled || error is CancellationError || (error as? URLError)?.code == .cancelled { throw error }
            if (error as? URLError) != nil { throw error }
        }
        jobQueue = (try? jobStore.pending()) ?? jobQueue
    }

    /// Saved on the device first, so it shows at once and survives being offline.
    @discardableResult
    func queueCalendar(_ change: CalendarChange) -> Bool {
        do {
            try calendarOutbox.append(change)
            Task { await reloadCalendar() }
            requestSync()
            return true
        } catch { message = error.localizedDescription; return false }
    }

    /// A clip recorded into the event form, kept with the queue until Save
    /// sends it or Cancel throws it away.
    func stageCalendarClip(_ recorded: URL) -> String? {
        do { return try calendarOutbox.stageClip(from: recorded) }
        catch { message = error.localizedDescription; return nil }
    }

    func discardCalendarClip(_ id: String) { calendarOutbox.discardClip(id) }

    @discardableResult
    private func sendCalendarEvents(using api: JournalAPI) async throws -> Bool {
        let pending = (try? calendarOutbox.list()) ?? []
        guard !pending.isEmpty else { return false }
        // What the day view shows for the queued sleep times, captured before they leave the outbox.
        let shownSleep = CalendarSleep.overlay(sleepCache, pending: pending)
        var failure: Error?
        do {
            let refused = try await calendarSyncer.run(using: api)
            if !refused.isEmpty { message = refused.joined(separator: "\n") }
        } catch {
            if Task.isCancelled || error is CancellationError || (error as? URLError)?.code == .cancelled { failure = error }
            else if (error as? URLError) != nil { failure = error }
        }
        await keepSentSleep(pending, shown: shownSleep, refresh: failure == nil)
        if let failure { throw failure }
        return true
    }

    /// A sent sleep time leaves the outbox, and with it the overlay that drew
    /// it — the cache still holds the server's answer from before the change.
    /// So the cache takes what was shown, neighbours included, and then the
    /// server's own reading of the day replaces it.
    private func keepSentSleep(_ sent: [CalendarOp], shown: [String: SleepDay], refresh: Bool) async {
        let kept = CalendarSleep.keepSent(sleepCache, shown: shown, sent: sent,
                                          stillQueued: (try? calendarOutbox.list()) ?? [])
        guard !kept.landed.isEmpty else { return }
        try? JSONEncoder().encode(kept.cache).write(to: sleepCacheURL, options: .atomic)
        if refresh { for date in kept.landed { await refreshSleep(date) } }
        await reloadCalendar()
    }

    func discard(_ item: ChatRecording) {
        do { try chatRecordings.remove(item) } catch { message = error.localizedDescription }
        reloadQueues()
    }

    /// A to-do said into the Todo tab's mic: kept here and sent, and the
    /// server makes the to-do from it. Nothing waits on the answer.
    func queueTodoRecording(_ clip: URL) {
        do {
            try todoRecordings.add(clip: clip)
            todoRecordingQueue = try todoRecordings.list()
        } catch { message = error.localizedDescription; return }
        requestSync()
    }

    func discard(_ item: TodoRecording) {
        do { try todoRecordings.remove(item) } catch { message = error.localizedDescription }
        reloadQueues()
    }

    private func workoutCache(_ name: String) -> URL { workouts.root.appendingPathComponent("\(name).cache") }

    /// For the Workout page as it opens.
    func refreshServerWorkouts() async {
        guard let api = chatAPI() else { return }
        await refreshWorkouts(using: api)
    }

    /// For the Daily page as it opens.
    func refreshDailyStatus() async {
        guard let api = chatAPI() else { return }
        await refreshDaily(using: api)
        await refreshSleep(using: api)
    }

    private func refreshWorkouts(using api: JournalAPI) async {
        if let recent = try? await api.recentExercises() {
            recentExercises = recent
            try? JSONEncoder().encode(recent).write(to: workoutCache("recent"), options: .atomic)
        }
        if let sessions = try? await api.recentWorkouts(limit: 4) {
            recentWorkouts = sessions
            try? JSONEncoder().encode(sessions).write(to: workoutCache("sessions"), options: .atomic)
        }
    }

    // MARK: Daily

    func logWeight(_ weight: Double) -> Bool { logDaily { try $0.logWeight(weight) } }

    func logCalories(_ calories: Int, description: String) -> Bool {
        logDaily { try $0.logCalories(calories, description: description) }
    }

    func logSpending(_ amountCents: Int, category: String) -> Bool {
        logDaily { try $0.logSpending(amountCents, category: category) }
    }

    func deleteDailyEntry(id: String, kind: DailyLog.Kind, day: String) {
        _ = logDaily { try $0.delete(id: id, kind: kind, day: day) }
    }

    func logSelfie(_ image: UIImage) -> Bool {
        logDaily { store in
            guard let jpeg = image.jpegData(compressionQuality: 0.85) else { throw DailyError.missingImage }
            return try store.logSelfie(jpeg: jpeg)
        }
    }

    /// Drops a log the server refused; nothing else can make it succeed.
    func discard(_ log: DailyLog) {
        do { try daily.remove(log) } catch { message = error.localizedDescription }
        reloadQueues()
    }

    private func logDaily(_ make: (DailyStore) throws -> DailyLog) -> Bool {
        do { _ = try make(daily); reloadQueues(); requestSync(); return true }
        catch { message = error.localizedDescription; return false }
    }

    /// Reads the server's record of today, and the selfie's thumbnail when this
    /// device doesn't already hold the picture. Failing here fails nothing else.
    private func refreshDaily(using api: JournalAPI) async {
        let day = DayKey.of(Date())
        guard let status = try? await api.dailyStatus(day: day) else { return }
        dailyStatus = status
        if let selfie = status.selfie, selfieThumbnail?.id != selfie.id,
           let data = try? await api.selfieThumbnail(selfie.id) {
            selfieThumbnail = (selfie.id, data)
        }
    }

    // Not `.json`: the capture store reads every .json in its root as a capture.
    private var weatherCache: URL { store.root.appendingPathComponent("weather-today.cache") }
    private var healthSleepCache: URL { store.root.appendingPathComponent("sleep-week.cache") }

    private func refreshSleep(using api: JournalAPI) async {
        do {
            let fresh = try await api.sleepWeek(ending: DayKey.of(Date()))
            sleepWeek = fresh
            sleepError = nil
            try? JSONEncoder().encode(fresh).write(to: healthSleepCache, options: .atomic)
        } catch {
            sleepError = "Could not refresh sleep. Showing the last available readings."
        }
    }

    /// The forecast changes hourly at most, and every sync would otherwise ask.
    private func refreshWeather(using api: JournalAPI) async {
        // A new fix moves the forecast to where the phone is now.
        if let fix = unsentFix,
           let fresh = try? await api.updateWeatherLocation(latitude: fix.latitude, longitude: fix.longitude) {
            unsentFix = nil
            return keepWeather(fresh)
        }
        if let weatherFetchedAt, Date().timeIntervalSince(weatherFetchedAt) < 10 * 60,
           weather?.isFor(day: DayKey.of(Date())) == true { return }
        guard let fresh = try? await api.weatherToday() else { return }
        keepWeather(fresh)
    }

    private func keepWeather(_ fresh: WeatherDay) {
        weather = fresh
        weatherFetchedAt = Date()
        try? JSONEncoder().encode(fresh).write(to: weatherCache, options: .atomic)
    }

    /// Copies something just picked into the draft.
    func stage(_ make: (CaptureStore) throws -> CaptureFile) {
        do { _ = try make(store) } catch { message = error.localizedDescription }
        reloadCaptures()
    }

    /// A photo just taken with the camera, into the composer's draft (`entryID`
    /// nil) or an edited entry's. Shared by the camera button and the Action Button.
    /// `metadata` is what the camera wrote about the shot; kept in the JPEG,
    /// so the server reads the same EXIF a photo from the library carries.
    func stageCameraPhoto(_ image: UIImage, metadata: [String: Any]? = nil, into entryID: String? = nil) {
        guard let data = MediaImport.cameraJPEG(image, metadata: metadata) else { return }
        stage { try $0.stageFile(data: data, name: Self.photoName("jpg"), contentType: "image/jpeg",
                                 into: entryID, capturedAt: Date()) }
    }

    /// A video from the camera or the library, dated by its own metadata.
    /// `source` is a temporary copy, removed once staged.
    func stageMovie(_ source: URL, contentType: String?, name: String? = nil, into entryID: String? = nil,
                    capturedAt: Date? = nil) async {
        defer { try? FileManager.default.removeItem(at: source) }
        let taken = await MediaImport.creationDate(of: source, mime: contentType)
        stage { try $0.stageFile(from: source, name: name ?? Self.videoName(source.pathExtension),
                                 contentType: contentType ?? "video/quicktime", into: entryID,
                                 capturedAt: taken ?? capturedAt) }
    }

    /// A Live Photo: its still and its clip, as one staged file.
    func stageLivePhoto(_ live: MediaImport.LivePhotoFiles, into entryID: String? = nil) {
        defer { try? FileManager.default.removeItem(at: live.motion.deletingLastPathComponent()) }
        let ext = UTType(mimeType: live.stillType)?.preferredFilenameExtension ?? "heic"
        stage { try $0.stageLivePhoto(still: live.still, stillType: live.stillType, motion: live.motion,
                                      motionType: live.motionType, name: Self.photoName(ext), into: entryID) }
    }

    static func videoName(_ ext: String) -> String {
        "Video \(Date().formatted(.iso8601.year().month().day().time(includingFractionalSeconds: false))).\(ext.isEmpty ? "mov" : ext.lowercased())"
    }

    static func photoName(_ ext: String) -> String {
        "Photo \(Date().formatted(.iso8601.year().month().day().time(includingFractionalSeconds: false))).\(ext)"
    }

    func discard(_ file: CaptureFile) {
        do { try store.discardStaged(file) } catch { message = error.localizedDescription }
        reloadCaptures()
    }

    func discard(_ clip: CaptureClip) {
        if recorder.activeID == clip.attachmentID { recorder.stop() }
        do { try store.discard(clip) } catch { message = error.localizedDescription }
        reloadCaptures()
    }

    func login(address: String, password: String, code: String) async -> Bool {
        guard !signingIn else { return false }
        signingIn = true
        defer { signingIn = false }
        do {
            let url = try ServerAddress.parse(address)
            if let server, server != url { throw CaptureError.differentServer }
            let api = try JournalAPI(server: url, token: nil, allowCellular: allowCellular)
            let value = try await api.login(password: password, code: code)
            try store.bind(to: url)
            server = url
            try SessionToken.save(value, server: url)
            SharedSignIn.save(server: url, token: value)
            try transfers.resumeAuthentication(now: Date())
            token = value
            signedIn = true
            message = nil
            capabilities = nil
            requestSync(manual: true)
            return true
        } catch { message = error.localizedDescription; return false }
    }

    func signOut() {
        cancelSync()
        pauseLibrary()
        pauseFicDownloads()
        ficQueue.removeAll(); ficTailOnly.removeAll()
        do {
            if let server { try SessionToken.remove(server: server) }
            SharedSignIn.remove()
            token = nil
            signedIn = false
            apis = [:]
            apisFor = nil
            capabilities = nil
            onBackgroundSyncNeeded?()
        } catch { message = error.localizedDescription }
    }

    /// A local change: sync once things settle for a second, so a burst of
    /// taps is one pass. Manual ("Sync now", pull to refresh) is a full pass now.
    func requestSync(manual: Bool = false) {
        onBackgroundSyncNeeded?()
        if manual {
            do { try transfers.retryWaiting(now: Date()) }
            catch { message = error.localizedDescription; return }
            startSync(.full)
            return
        }
        pendingRequest?.cancel()
        pendingRequest = Task { [weak self] in
            try? await Task.sleep(nanoseconds: 1_000_000_000)
            guard !Task.isCancelled else { return }
            self?.startSync(.changes)
        }
    }

    /// Back in the foreground: everything, including what is fetched rather than replicated.
    func syncOnForeground() { startSync(.full) }

    /// The foreground's periodic check: one request asks whether the server
    /// has anything new, and only what it names is pulled. Outboxes with
    /// nothing in them make no request at all.
    func checkIn() { startSync(.changes) }

    private func startSync(_ mode: SyncMode) {
        guard UIApplication.shared.applicationState == .active, signedIn, let server, let token else { return }
        guard !syncing, !backgroundSyncing else {
            // Asked for mid-pass: run it after, so nothing waits for the next check-in.
            queuedMode = queuedMode == .full || mode == .full ? .full : .changes
            return
        }
        syncing = true
        syncingTask = Task { [weak self] in
            guard let self else { return false }
            let ok = await performSync(server: server, token: token, mode: mode)
            if let next = queuedMode, !Task.isCancelled {
                queuedMode = nil
                startSync(next)
            }
            return ok
        }
    }

    func nextBackgroundSync() throws -> Date? {
        try BackgroundSyncPlan.next(captures: store.list(), attempts: transfers.all(),
            hasEdits: replica.edits().contains { $0.state == "pending" }
                || daily.list().contains { $0.state == .pending }
                || workouts.list().contains { $0.state == .pending }
                || !activityOutbox.list().isEmpty
                || drawingPublications.all().contains { $0.state == "pending" }
                || !ficActivity.list().isEmpty
                || !todoOutbox.list().isEmpty
                || todoRecordings.list().contains { $0.state == .pending }
                || !(widgetTodoOutbox?.list().isEmpty ?? true)
                || !jobStore.pending().isEmpty
                || !screenshots.list().isEmpty
                || TrailSync.isDue(trail.outbox)
                || (healthSyncEnabled && HealthSync.isDue(healthState.status(), now: Date())), signedIn: signedIn,
            enabled: backgroundSyncEnabled, now: Date())
    }

    func syncInBackground() async -> Bool {
        guard !syncing, !Task.isCancelled, signedIn, let server, let token,
              backgroundSyncEnabled else { return false }
        syncing = true; backgroundSyncing = true
        defer { backgroundSyncing = false }
        // Its own task, so the background lease's expiry can cancel it through `cancelSync`.
        let task = Task { await performSync(server: server, token: token, mode: .full) }
        syncingTask = task
        return await withTaskCancellationHandler { await task.value } onCancel: { task.cancel() }
    }

    func leaveForeground() {
        if !backgroundSyncing { cancelSync() }
        pauseLibrary()
        pauseFicDownloads()
        onBackgroundSyncNeeded?()
    }

    func backgroundPreferenceChanged() {
        if backgroundSyncing { cancelSync() }
        onBackgroundSyncNeeded?()
    }

    /// The journal & library scope the UI's sync keeps current.
    private static let journalScope = [
        "journal_entries", "journal_attachments", "fics", "study_sources",
        "papers", "conversations", "knowledge_archives", "fic_folders", "fic_bookmarks",
    ]

    /// One pass: send what is waiting, then pull what changed. A `.changes`
    /// pass asks the server once which scopes have anything new and pulls only
    /// those; a `.full` pass (foreground, manual, background) pulls every
    /// scope and refreshes what is fetched rather than replicated.
    private func performSync(server: URL, token: String, mode: SyncMode) async -> Bool {
        timings = SyncTimings()
        let stalls = StallWatch()
        let full = mode == .full
        var changed: Set<String> = []
        // What this device had waiting before the pass, so only those screens reload.
        let hadCaptures = captures.contains { $0.state == .pending || ($0.kind == .food && $0.weather == nil) }
        let hadDaily = dailyLogs.contains { $0.state == .pending }
        let hadWorkouts = !workoutLogs.isEmpty
        let hadQueues = hadDaily || hadWorkouts || !chatRecordingQueue.isEmpty || !todoRecordingQueue.isEmpty || !todoQueue.isEmpty || !jobQueue.isEmpty
        defer {
            syncing = false
            timed("refresh screens") {
                if full || hadCaptures { reloadCaptures() }
                if full || hadQueues { reloadQueues() }
                if full || !changed.isDisjoint(with: Self.feedScope) {
                    Task { await reloadJournal() }
                }
                if full || !changed.isDisjoint(with: CalendarSync.collections) { Task { await reloadCalendar() } }
            }
            if full || !changed.isEmpty {
                syncChanges = SyncChanges(collections: changed, full: full, token: syncChanges.token + 1)
            }
            watchReceiver.sendServerReceipts()
            onBackgroundSyncNeeded?()
            timings.longestStall = stalls.stop()
            lastSyncReport = timings.summary()
        }
        do {
            try Task.checkCancellation()
            guard let api = sharedAPI(cellular: allowCellular) else { return false }
            // Push. Each step makes no request when its outbox is empty.
            // First: a voice message is a question someone is waiting on.
            if !chatRecordingQueue.isEmpty {
                try await timed("chat voice") { try await chatRecordingSyncer.run(using: api) }
                changed.insert(SyncChanges.chat)
            }
            if !todoRecordingQueue.isEmpty,
               try await timed("to-do voice", { try await todoRecordingSyncer.run(using: api) }) {
                changed.insert(SyncChanges.todos)
            }
            if try await timed("to-dos", { try await sendTodoChanges(using: api) }) { changed.insert(SyncChanges.todos) }
            try await timed("writing", { try await sendWriting(using: api) })
            try await timed("job decisions") { try await sendJobDecisions(using: api) }
            try await timed("fic imports") { try await sendFicImports(using: api) }
            if try await timed("calendar changes", { try await sendCalendarEvents(using: api) }) {
                changed.formUnion(CalendarSync.collections)
            }
            if !uploaderReconciled {
                // Once per launch, before anything new can be handed off: a
                // force-quit cancelled whatever the session was carrying.
                uploaderReconciled = true
                journalUploader.finished = { [weak self] in self?.requestSync() }
                await journalUploader.reconcile()
            }
            try await timed("uploads") { try await syncer.run(using: api) }
            try await timed("screenshots") { try await screenshots.run(using: api) }
            try await timed("daily") { try await dailySyncer.run(using: api) }
            try await timed("workouts") { try await workoutSyncer.run(using: api) }
            try await timed("activity state") { try await activitySyncer.run(using: api) }
            if full { await timed("current state") { await refreshActivityState(using: api) } }
            try await timed("reading activity") { try await ficActivitySyncer.run(using: api) }
            // What the server works out rather than replicates: after this
            // device sent something it changes, or on a full pass.
            if full || hadWorkouts { await timed("workout history") { await refreshWorkouts(using: api) } }
            if full || hadDaily { await timed("daily status") { await refreshDaily(using: api) } }
            await timed("weather") { await refreshWeather(using: api) }
            if full { await timed("places") { await refreshPlaces(using: api) } }
            if full { await timed("job profile") { await refreshJobProfileReminder(using: api) } }

            // Pull.
            let caps = try await timed("capabilities") { try await serverCapabilities(api) }
            let calendar = CalendarSync.supported(by: caps.collections)
            let food = FoodSync.supported(by: caps.collections)
            let spending = SpendingSync.supported(by: caps.collections)
            let libraryScope = LibraryDownload.collections(knowledge: UserDefaults.standard.bool(forKey: "downloadKnowledge"))
            let tracking = FicLibrary.supported(by: caps.collections)
            var scopes = [Self.journalScope, CalendarSync.collections, libraryScope, FoodSync.collections,
                          SpendingSync.collections]
            if tracking { scopes.append(FicLibrary.trackingCollections) }
            var pull = scopes.map { _ in true }
            if !full, caps.syncStatus {
                pull = try await timed("check for changes") { try await replicaSyncer.scopesToPull(using: api, scopes: scopes) }
            }
            let editsWaiting = !pendingEdits.isEmpty || ((try? replica.edits().contains { $0.state == "pending" }) ?? false)
            if pull[0] || editsWaiting {
                changed.formUnion(try await timed("journal & library") {
                    try await replicaSyncer.run(using: api, collections: Self.journalScope)
                })
            }
            // Its own scope, so a server without it never fails the journal's sync.
            if food, pull[3] {
                changed.formUnion(try await timed("food log") {
                    try await replicaSyncer.run(using: api, collections: FoodSync.collections)
                })
            }
            // Read marks and forum reactions: their own scope, like food.
            if tracking, pull[5] {
                changed.formUnion(try await timed("reading marks") {
                    try await replicaSyncer.run(using: api, collections: FicLibrary.trackingCollections)
                })
            }
            if spending, pull[4] {
                changed.formUnion(try await timed("spending") {
                    try await replicaSyncer.run(using: api, collections: SpendingSync.collections)
                })
            }
            if calendar, pull[1] {
                changed.formUnion(try await timed("calendar") {
                    try await replicaSyncer.run(using: api, collections: CalendarSync.collections, sendEdits: false)
                })
            }
            if calendar, full { await timed("sleep") { await refreshSleep(DayKey.of(Date())) } }
            try await timed("drawings") {
                for publication in try drawingPublications.all() where publication.state == "pending" {
                    try Task.checkCancellation()
                    let reply = try await api.publishDrawing(publication, store: drawingPublications)
                    try drawingPublications.receive(reply, for: publication)
                    changed.insert(SyncChanges.drawings)
                }
            }
            if !downloadingLibrary, pull[2] {
                try await timed("library text") {
                    try await libraryWorker.updateText(using: api, collections: libraryScope)
                }
                changed.formUnion(await libraryWorker.takeTextChanges())
                // The server stopped accepting the library's cursor (its history
                // was compacted while this device was away): only a Wi-Fi
                // download can bring the text up to date again. Remembered
                // across launches, and tried at most every ten minutes, since
                // off Wi-Fi it can only fail.
                if await libraryWorker.needsBootstrap { UserDefaults.standard.set(true, forKey: Self.libraryStaleKey) }
            }
            if UserDefaults.standard.bool(forKey: Self.libraryStaleKey), !downloadingLibrary,
               libraryRetryAt.map({ Date() >= $0 }) ?? true {
                libraryRetryAt = Date().addingTimeInterval(600)
                startLibraryDownload()
            }
            try await timed("location") { try await syncTrail(using: api) }
            if full { await timed("day maps") { await refreshLocationDays(using: api) } }
            try await timed("health") { try await syncHealth(using: api, force: full) }
            // Once per device, after everything else has synced: never at launch,
            // where building the indexes on a large library outlasted the watchdog.
            try await timed("replica upkeep") { try await replicaSyncer.maintain() }
            // Anything ticked off while this pass was busy uploading.
            if try await timed("to-dos", { try await sendTodoChanges(using: api) }) { changed.insert(SyncChanges.todos) }
            try await timed("writing", { try await sendWriting(using: api) })
            if full || changed.contains("journal_entries") { tidyCaptures() }
            let retry = try transfers.all().compactMap(\.retryAt).min()
            syncMessage = retry.map { "Uploads will retry after \($0.formatted(date: .omitted, time: .shortened))." }
            return true
        } catch {
            if Task.isCancelled || error is CancellationError || (error as? URLError)?.code == .cancelled { return false }
            // Being offline is normal; don't show an alert every retry.
            syncMessage = error.localizedDescription
            if let failure = error as? HTTPFailure {
                if [401, 403].contains(failure.status) { signedIn = false }
                // Perhaps a different server now: ask again next pass.
                if (400..<500).contains(failure.status) { capabilities = nil }
            }
            return false
        }
    }

    private func serverCapabilities(_ api: JournalAPI) async throws -> SyncCapabilities {
        if let capabilities { return capabilities }
        let fetched = try await api.serverCapabilities()
        capabilities = fetched
        return fetched
    }

    /// Settles synced journal captures against the replica's entries: marks
    /// one deleted elsewhere, drops one the entry now stands in for.
    private func tidyCaptures() {
        do {
            if try store.tidySynced(entry: { [replica] id in
                let elsewhere = try ["food_entries", "spending_logs"].contains {
                    try replica.record(collection: $0, id: id).map { !$0.deleted } ?? false
                }
                return .of(journalDeleted: try replica.record(collection: "journal_entries", id: id)?.deleted,
                           filedElsewhere: elsewhere)
            }) > 0 { reloadCaptures() }
        } catch { /* Tidying only: the next pass tries again. */ }
    }

    /// The last pass's step times, for Settings → Transfers.
    @Published private(set) var lastSyncReport: String?
    private var timings = SyncTimings()

    private func timed<T>(_ step: String, _ work: () async throws -> T) async rethrows -> T {
        let start = Date()
        defer { timings.record(step, seconds: Date().timeIntervalSince(start)) }
        return try await work()
    }

    private func timed<T>(_ step: String, _ work: () throws -> T) rethrows -> T {
        let start = Date()
        defer { timings.record(step, seconds: Date().timeIntervalSince(start)) }
        return try work()
    }

    /// Cancelling the pass's task cancels its requests; the shared session
    /// itself stays usable for the next one.
    func cancelSync() {
        pendingRequest?.cancel()
        queuedMode = nil
        syncingTask?.cancel()
    }

    func startLibraryDownload() {
        guard !downloadingLibrary, let api = sharedAPI(cellular: false) else { return }
        downloadingLibrary = true
        libraryMessage = "Downloading reading content over Wi-Fi…"
        libraryProgressGate.reset()
        let collections = LibraryDownload.collections(
            knowledge: UserDefaults.standard.bool(forKey: "downloadKnowledge"))
        let selected = MediaDescriptor.collections.filter {
            UserDefaults.standard.object(forKey: "download-\($0)") as? Bool != false
        }
        let configured = UserDefaults.standard.integer(forKey: "libraryBudgetGB")
        let gigabytes = max(1, configured == 0 ? 20 : configured)
        libraryTask = Task {
            defer {
                downloadingLibrary = false; libraryTask = nil
                refreshLibraryBytes()
                syncChanges = SyncChanges(collections: Set(collections + ["fics"]), full: false, token: syncChanges.token + 1)
            }
            do {
                try Task.checkCancellation()
                let supported = try await libraryWorker.download(using: api, collections: collections,
                    mediaCollections: selected, budget: Int64(gigabytes) * 1024 * 1024 * 1024) { [weak self] status in
                        await self?.showLibraryProgress(status)
                    }
                UserDefaults.standard.set(false, forKey: Self.libraryStaleKey)
                libraryMessage = !supported.contains("fics") && selected.contains("fics")
                    ? "Downloads complete. Update the server to include PDF books."
                    : "Reading text and available active media downloaded. Archive videos are excluded."
            } catch {
                if Task.isCancelled || error is CancellationError || (error as? URLError)?.code == .cancelled {
                    libraryMessage = "Downloads paused. Saved content is available; resume over Wi-Fi."
                } else { libraryMessage = error.localizedDescription }
            }
        }
    }

    /// Every screen that shows anything from this model re-renders on each
    /// message, and a media download reports every megabyte: two a second is
    /// plenty to read. The final message is set directly, never throttled.
    private var libraryProgressGate = ProgressThrottle()
    private func showLibraryProgress(_ status: String) {
        guard libraryProgressGate.ready(now: ProcessInfo.processInfo.systemUptime) else { return }
        libraryMessage = status
    }

    func pauseLibrary() {
        libraryTask?.cancel()
    }

    // MARK: Fic downloads

    /// Whether `book` can be read without the network: its PDF, or as many
    /// chapters as the server says it has.
    func isFicOnDevice(_ book: SyncChange) -> Bool {
        if book.data?["sourceType"]?.string == "pdf" {
            return (try? media.downloaded(collection: "fics", id: book.id)) != nil
        }
        let local = (try? replica.relatedCount(collection: "fic_chapters", field: "ficId", value: book.id)) ?? 0
        let expected = book.data?["chapterCount"]?.number.map(Int.init) ?? 1
        return local > 0 && local >= expected
    }

    /// Which of these books are wholly on the device, for the library list's
    /// badge: chapters counted for the page in one query, not one per row.
    func ficsOnDevice(_ books: [SyncChange]) -> Set<String> {
        let text = books.filter { $0.data?["sourceType"]?.string != "pdf" }
        return ficsOnDevice(books, chapterCounts: (try? replica.chapterCounts(bookIDs: text.map(\.id))) ?? [:])
    }

    /// The same, with the chapters already counted (off the main thread).
    func ficsOnDevice(_ books: [SyncChange], chapterCounts counts: [String: Int]) -> Set<String> {
        var out = Set<String>()
        for book in books {
            if book.data?["sourceType"]?.string == "pdf" {
                if (try? media.downloaded(collection: "fics", id: book.id)) != nil { out.insert(book.id) }
            } else {
                let local = counts[book.id] ?? 0
                if local > 0, local >= book.data?["chapterCount"]?.number.map(Int.init) ?? 1 { out.insert(book.id) }
            }
        }
        return out
    }

    /// Asks the server to read the forums' alerts and queue whatever they
    /// mention. The server answers at once and reads them on its own time;
    /// this waits for its summary in short polls, so leaving the screen or
    /// the app no longer times it out. The chapters it fetches arrive through
    /// the following syncs; one is asked for now for what it queued.
    func refreshFicsOnServer() async {
        guard !refreshingFics else { return }
        guard let api = chatAPI() else { message = "Sign in to refresh the library on the server."; return }
        refreshingFics = true
        defer { refreshingFics = false }
        do {
            message = try await api.refreshFicAlerts().summary
            requestSync()
        } catch { message = error.localizedDescription }
    }

    /// A pull to refresh: a pass now, waited out, including one that was
    /// already running and anything queued behind it.
    func syncNow() async {
        startSync(.changes)
        let deadline = Date().addingTimeInterval(120)
        while (syncing || queuedMode != nil), Date() < deadline, !Task.isCancelled {
            if let task = syncingTask { _ = await task.value }
            // A background pass has no task here to wait on.
            if syncing || queuedMode != nil { try? await Task.sleep(for: .milliseconds(250)) }
        }
    }

    /// Queues one fic for an update on the server, or takes it back out if it
    /// was already waiting. `deep` also re-reads chapters the author edited.
    /// Change books' rating, review, shelf or folders on this device; they
    /// sync when connected. False when it couldn't be saved.
    @discardableResult
    func editFics(_ ids: [String], _ changes: [String: JSONValue]) -> Bool {
        do {
            for id in ids { try replica.queueFicEdit(bookID: id, changes) }
        } catch {
            message = error.localizedDescription
            return false
        }
        libraryRevision += 1
        requestSync()
        return true
    }

    /// Like a forum chapter, or take the like back; the server makes it on the
    /// forum. `assumed` is opening it on the site: it shows as liked and the
    /// server sends nothing, since the user presses Like there.
    func likeChapter(bookID: String, chapterID: String, liked: Bool, assumed: Bool = false) {
        do { try replica.setChapterLiked(bookID: bookID, chapterID: chapterID, liked: liked, assumed: assumed) }
        catch { message = error.localizedDescription; return }
        libraryRevision += 1
        requestSync()
    }

    func refetchChapter(_ chapter: SyncChange) async {
        guard let api = chatAPI() else { message = "Sign in to re-get chapters from the server."; return }
        do {
            try await api.refetchFicChapter(chapter.id)
            message = "“\(chapter.title)” is being re-read from the site. The new text arrives with the next sync."
        } catch { message = error.localizedDescription }
    }

    func markChapters(bookID: String, chapterIDs: [String], read: Bool) {
        do { try replica.setChaptersRead(bookID: bookID, chapterIDs: chapterIDs, read: read) }
        catch { message = error.localizedDescription; return }
        libraryRevision += 1
        requestSync()
    }

    /// Removes the book's continue point if it is in this chapter, now that
    /// the chapter has been read past. Returns whether it did.
    func clearContinue(bookID: String, chapterID: String, reachedEnd: Bool) -> Bool {
        do {
            guard try replica.clearContinue(bookID: bookID, chapterID: chapterID, reachedEnd: reachedEnd) else { return false }
        } catch { message = error.localizedDescription; return false }
        libraryRevision += 1
        requestSync()
        return true
    }

    func checkFicForUpdates(_ book: SyncChange, deep: Bool, force: Bool = false) async {
        guard let api = chatAPI() else { message = "Sign in to update fics on the server."; return }
        do { message = try await api.checkFicForUpdates(book.id, deep: deep, force: force).summary(title: book.title) }
        catch { message = error.localizedDescription }
    }

    /// Opening a fic that isn't on the device puts it at the front of the
    /// queue and starts it now, ahead of the library download and of any fic
    /// opened before it. Over any connection: opening a book is asking for it.
    func ensureFicOnDevice(_ book: SyncChange) {
        guard canDownloadFics, !isFicOnDevice(book) else { return }
        ficErrors[book.id] = nil
        // Past the chapters already here: a fic with one new chapter fetches one.
        let outline = ficQueue.contains(book.id) ? [] : (try? replica.chapterOutline(bookID: book.id)) ?? []
        let start = FicResume.key(after: outline)
        if !start.isEmpty { ficTailOnly.insert(book.id) }
        let headChanged = ficQueue.prioritize(book.id, title: book.title, after: start)
        guard headChanged || ficTask == nil else { return }
        if downloadingLibrary {
            resumeLibraryAfterFics = true
            pauseLibrary()
        }
        restartFicDownloads()
    }

    /// Picks the queue back up after the app returns to the foreground.
    func resumeFicDownloads() {
        guard ficTask == nil, !ficQueue.isEmpty, canDownloadFics else { return }
        restartFicDownloads()
    }

    /// Signed in, or (debug builds) talking to the library fixture's stand-in server.
    var canDownloadFics: Bool {
        #if DEBUG
        if LibraryFixture.isActive { return true }
        #endif
        return signedIn
    }

    /// What a fic downloads from: the server, or the fixture's stand-in.
    /// Made per fic, since `pauseFicDownloads` cancels the one in use.
    private func ficTransport() -> (() throws -> FicDownloadTransport)? {
        #if DEBUG
        if LibraryFixture.isActive { return { LibraryFixture.Transport() } }
        #endif
        guard let api = sharedAPI(cellular: true) else { return nil }
        return { api }
    }

    /// A chapter picture: the copy on the device, or fetched now and kept.
    /// Nil offline, or when the server no longer has it.
    func ficImage(_ image: FicImageReference) async -> URL? {
        if let file = ficImages.file(image) { return file }
        guard let transport = ficTransport() else { return nil }
        guard let fetcher = try? transport() as? FicImageTransport,
              let data = try? await fetcher.ficImage(image) else { return nil }
        return try? ficImages.save(data, for: image)
    }

    func pauseFicDownloads() {
        ficTask?.cancel()
        ficTask = nil
        ficDownload = nil
    }

    private func restartFicDownloads() {
        let previous = ficTask, library = libraryTask
        previous?.cancel()
        ficTask = Task {
            // Only one writer at a time: let whatever was running let go first.
            await previous?.value
            await library?.value
            await runFicQueue()
        }
    }

    private func runFicQueue() async {
        while let entry = ficQueue.head {
            guard !Task.isCancelled else { return }
            guard let transport = ficTransport() else { break }
            ficDownload = FicDownloadStatus(id: entry.id, title: entry.title, fraction: 0, doneBytes: 0, totalBytes: 0,
                                            secondsLeft: nil)
            ficEstimate = TransferEstimate(started: Date())
            ficProgressGate.reset()
            do {
                try await libraryWorker.downloadFic(entry.id, after: entry.after, using: try transport()) { [weak self] progress in
                    await self?.showFicProgress(entry, progress)
                }
                ficQueue.remove(entry.id)
                if ficTailOnly.remove(entry.id) != nil,
                   let book = try? replica.record(collection: "fics", id: entry.id), !isFicOnDevice(book) {
                    ficQueue.prioritize(entry.id, title: entry.title)
                }
            } catch {
                if Task.isCancelled || error is CancellationError || (error as? URLError)?.code == .cancelled {
                    // Pages saved since the last throttled update are on the
                    // device too: show them, as finishing would have.
                    ficDownloadRevision += 1
                    return
                }
                ficErrors[entry.id] = error.localizedDescription
                ficQueue.remove(entry.id); ficTailOnly.remove(entry.id)
            }
            ficDownloadRevision += 1
        }
        ficDownload = nil
        ficTask = nil
        refreshLibraryBytes()
        if resumeLibraryAfterFics, ficQueue.isEmpty {
            resumeLibraryAfterFics = false
            startLibraryDownload()
        }
    }

    /// The resume cursor is kept on every page; what the screens show is
    /// throttled like the library's, and the page count catches up when the
    /// fic finishes or is paused (`runFicQueue` bumps the revision then).
    private var ficProgressGate = ProgressThrottle()
    private func showFicProgress(_ entry: FicQueue.Entry, _ progress: FicDownloadProgress) {
        guard ficQueue.head?.id == entry.id else { return }
        ficQueue.record(entry.id, after: progress.after)
        guard ficProgressGate.ready(now: ProcessInfo.processInfo.systemUptime) else { return }
        ficDownload = FicDownloadStatus(id: entry.id, title: entry.title, fraction: progress.fraction,
            doneBytes: progress.doneBytes, totalBytes: progress.totalBytes,
            secondsLeft: ficEstimate.secondsLeft(done: progress.doneBytes, total: progress.totalBytes, now: Date()))
        ficDownloadRevision += 1
    }

    func removeLibraryMedia() {
        guard !downloadingLibrary else { return }
        do {
            try media.removeDownloadedCopies()
            try ficImages.removeAll()
            libraryMessage = "Downloaded media removed. Captures and server originals are retained."
            refreshLibraryBytes()
        } catch { message = error.localizedDescription }
    }

    func removeLibraryMedia(collection: String, id: String) -> Bool {
        guard !downloadingLibrary else { return false }
        do {
            let freed = try media.removeDownloadedCopy(collection: collection, id: id)
            libraryMessage = "Device copy removed. \(ByteCountFormatter.string(fromByteCount: freed, countStyle: .file)) freed. Shared files may remain for other items."
            refreshLibraryBytes()
            return true
        } catch { message = error.localizedDescription; return false }
    }

    func edit(_ record: SyncChange, content: String, title: String) -> Bool {
        do {
            _ = try replica.queue(record: record, data: ["content": .string(content), "title": .string(title)])
            Task { await reloadJournal() }; requestSync(); return true
        } catch { message = error.localizedDescription; return false }
    }

    /// Save on an edited server entry (a journal entry or a meal): the changed
    /// words go to the replica's outbox, revision-checked, and whatever was
    /// recorded, photographed or attached goes up under the entry. `changes`
    /// holds only the fields that differ from the record. A recording still
    /// running is stopped into the entry's draft first.
    func saveEdit(_ record: SyncChange, changes: [String: JSONValue], linkURLs: [String] = []) -> Bool {
        if recorder.activeID != nil { recorder.stop() }
        let kind: CaptureKind = record.collection == "food_entries" ? .food
            : record.collection == "spending_logs" ? .spending : .journal
        do {
            // Checked before anything is written, so a refused addition never
            // leaves the words queued without it, or the reverse.
            if !changes.isEmpty, try replica.edits().contains(where: {
                $0.operation.collection == record.collection && $0.operation.recordId == record.id
            }) { throw ReplicaError.editAlreadyPending }
            if kind.isMediaLog, try !store.draft(for: record.id).files.allSatisfy(kind.accepts) {
                throw kind == .spending ? CaptureError.notSpendingMedia : CaptureError.notFoodMedia
            }
            try store.commitAdditions(to: record.id, kind: kind, linkURLs: linkURLs)
            if !changes.isEmpty { _ = try replica.queue(record: record, data: changes) }
            reload(); requestSync(); return true
        } catch { message = error.localizedDescription; reload(); return false }
    }

    /// Whether a capture's words can still change on this device: never once
    /// a send of it may have reached the server (see `Capture.mayBeOnServer`).
    func canEditText(_ capture: Capture) -> Bool {
        // An unreadable transfer record is not "never sent".
        do { return capture.canEditText(attempt: try transfers.load(capture.id)) } catch { return false }
    }

    /// Replaces a waiting entry's words before it is sent.
    func editText(_ capture: Capture, to text: String) -> Bool {
        do {
            try store.editText(capture.id, to: text, attempt: transfers.load(capture.id))
            reload(); return true
        } catch { message = error.localizedDescription; reload(); return false }
    }

    /// Chat's context sheet uses the same durable entry additions, without
    /// needing a replicated journal row or changing its original date.
    func commitJournalContextClips(_ entryID: String) -> Bool {
        if let active = recorder.activeID,
           entryDrafts[entryID]?.clips.contains(where: { $0.attachmentID == active }) == true {
            recorder.stop()
        }
        do {
            try store.commitAdditions(to: entryID, kind: .journal)
            reload(); requestSync(); return true
        } catch { message = error.localizedDescription; reload(); return false }
    }

    /// Cancel on an edited entry: drops what was staged for it.
    func discardEdit(_ entryID: String) {
        if recorder.activeID != nil { recorder.stop() }
        do { try store.discardDraft(for: entryID) } catch { message = error.localizedDescription }
        reload()
    }

    /// What this device has queued to add to `entryID` and not yet uploaded.
    func pendingAdditions(to entryID: String) -> [Capture] {
        captures.filter { $0.entryID == entryID && $0.state != .synced }
    }

    func delete(_ record: SyncChange) {
        do {
            _ = try replica.queue(record: record, data: [:], delete: true)
            Task { await reloadJournal() }; requestSync()
        } catch { message = error.localizedDescription }
    }

    func resolve(_ edit: PendingEdit, keepLocal: Bool) {
        do { try replica.resolve(edit, keepLocal: keepLocal); Task { await reloadJournal() }; requestSync() }
        catch { message = error.localizedDescription }
    }

    func retry(_ capture: Capture) {
        do {
            if capture.state == .interrupted {
                // Reject a broken/unfinalized AAC container without erasing it.
                let audio = try AVAudioPlayer(contentsOf: store.audioURL(capture))
                guard audio.duration > 0 else { throw CaptureError.missingAudio }
                try store.finishRecording(capture.id)
            } else {
                var item = try store.load(capture.id)
                guard item.state == .failed else { return }
                try transfers.retryNow(item.id, now: Date())
                item.state = .pending
                item.lastError = nil
                try store.save(item)
            }
            reloadCaptures()
            requestSync()
        } catch { message = error.localizedDescription }
    }
}

/// What the fic download indicator shows.
struct FicDownloadStatus: Equatable {
    let id: String
    let title: String
    let fraction: Double
    let doneBytes: Int64
    let totalBytes: Int64
    let secondsLeft: TimeInterval?

    var detail: String {
        let size = totalBytes > 0
            ? "\(ByteCountFormatter.string(fromByteCount: doneBytes, countStyle: .file)) of \(ByteCountFormatter.string(fromByteCount: totalBytes, countStyle: .file))"
            : "Starting…"
        return "\(Int((fraction * 100).rounded()))% · \(size) · \(TransferEstimate.describe(secondsLeft))"
    }
}

/// How much a sync pass does.
enum SyncMode { case changes, full }

/// What one sync pass (or library download) touched, so each screen reloads
/// for its own data only and keeps its place. `token` changes every time, so
/// two passes touching the same collections still both notify.
struct SyncChanges: Equatable {
    var collections: Set<String> = []
    /// A foreground, manual or background pass: everything fetched rather
    /// than replicated was refreshed too, so every screen may refresh.
    var full = false
    var token = 0

    func touches(_ names: Set<String>) -> Bool { full || !collections.isDisjoint(with: names) }

    /// Local outboxes, beside the replica's collection names.
    static let todos = "local:todos"
    static let chat = "local:chat"
    static let drawings = "local:drawings"
}

/// One read of the Journal feed, taken off the main thread.
private struct JournalFeedRead {
    let ficLabels: [String: [String]]
    let records: [SyncChange]
    let count: Int
    let attachments: [SyncChange]
    let meals: [SyncChange]
    let mealMedia: [SyncChange]
    let purchases: [SyncChange]
    let purchaseMedia: [SyncChange]
    let edits: [PendingEdit]
}
