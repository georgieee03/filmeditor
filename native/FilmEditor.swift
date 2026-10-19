import AppKit
import WebKit
import UniformTypeIdentifiers

struct NativeFailure: LocalizedError {
    let message: String
    var errorDescription: String? { message }
}

final class Backend {
    let process = Process()
    private let input = Pipe()
    private let output = Pipe()
    private let queue = DispatchQueue(label: "local.filmeditor.backend")
    private var buffer = Data()
    private var nextID = 0
    private var pending: [Int: (Result<Any, Error>) -> Void] = [:]
    var onReady: (() -> Void)?
    var onExit: ((Int32) -> Void)?

    func launch(resources: URL, workspace: String) throws {
        let raw = try Data(contentsOf: resources.appendingPathComponent("runtime.json"))
        guard let settings = try JSONSerialization.jsonObject(with: raw) as? [String: Any],
              let python = settings["python"] as? String else {
            throw NativeFailure(message: "The application runtime is incomplete. Rebuild FilmEditor.")
        }
        func resolve(_ value: String) -> String {
            value.replacingOccurrences(of: "@resources/", with: resources.path + "/")
        }
        process.executableURL = URL(fileURLWithPath: resolve(python))
        let source = resources.appendingPathComponent("app")
        process.arguments = ["-B", source.appendingPathComponent("app.py").path, "desktop", "--workspace", workspace]
        process.currentDirectoryURL = source
        var environment = ProcessInfo.processInfo.environment
        for (key, value) in (settings["environment"] as? [String: String] ?? [:]) {
            environment[key] = resolve(value)
        }
        environment["PYTHONDONTWRITEBYTECODE"] = "1"
        environment["PYTHONUNBUFFERED"] = "1"
        process.environment = environment
        process.standardInput = input
        process.standardOutput = output
        let logDirectory = URL(fileURLWithPath: workspace).appendingPathComponent(".film")
        try FileManager.default.createDirectory(at: logDirectory, withIntermediateDirectories: true,
                                               attributes: [.posixPermissions: 0o700])
        let log = logDirectory.appendingPathComponent("desktop.log")
        if !FileManager.default.fileExists(atPath: log.path) {
            FileManager.default.createFile(atPath: log.path, contents: nil, attributes: [.posixPermissions: 0o600])
        }
        let errorFile = try FileHandle(forWritingTo: log)
        try errorFile.seekToEnd()
        process.standardError = errorFile
        output.fileHandleForReading.readabilityHandler = { [weak self] handle in
            let data = handle.availableData
            guard !data.isEmpty else { handle.readabilityHandler = nil; return }
            self?.queue.async { [weak self] in self?.consume(data) }
        }
        process.terminationHandler = { [weak self] process in
            self?.queue.async { [weak self] in
                guard let self else { return }
                let callbacks = self.pending.values
                self.pending.removeAll()
                DispatchQueue.main.async {
                    for callback in callbacks { callback(.failure(NativeFailure(message: "The editing backend stopped."))) }
                    self.onExit?(process.terminationStatus)
                }
            }
        }
        try process.run()
    }

    private func consume(_ data: Data) {
        buffer.append(data)
        while let end = buffer.firstIndex(of: 10) {
            let line = buffer.subdata(in: buffer.startIndex..<end)
            buffer.removeSubrange(buffer.startIndex...end)
            guard let message = (try? JSONSerialization.jsonObject(with: line)) as? [String: Any] else { continue }
            if message["event"] as? String == "ready" {
                DispatchQueue.main.async { [weak self] in self?.onReady?() }
            } else if let id = message["id"] as? Int, let callback = pending.removeValue(forKey: id) {
                let result: Result<Any, Error>
                if let error = message["error"] as? String { result = .failure(NativeFailure(message: error)) }
                else { result = .success(message["result"] ?? NSNull()) }
                DispatchQueue.main.async { callback(result) }
            }
        }
    }

    func request(operation: String = "api", project: String = "legacy", body: [String: Any] = [:],
                 route: String? = nil, completion: @escaping (Result<Any, Error>) -> Void) {
        queue.async {
            guard self.process.isRunning else {
                DispatchQueue.main.async { completion(.failure(NativeFailure(message: "FilmEditor is starting or has stopped."))) }
                return
            }
            self.nextID += 1
            let id = self.nextID
            var message: [String: Any] = ["id": id, "operation": operation, "project": project]
            if let route { message["route"] = route }
            // The absence of body means GET; callers put POST payload in body["body"].
            if operation == "api" { if let payload = body["body"] { message["body"] = payload } }
            else { message["body"] = body }
            self.pending[id] = completion
            do {
                var data = try JSONSerialization.data(withJSONObject: message)
                data.append(10)
                try self.input.fileHandleForWriting.write(contentsOf: data)
            } catch {
                self.pending.removeValue(forKey: id)
                DispatchQueue.main.async { completion(.failure(error)) }
            }
        }
    }

    func shutdown() {
        queue.async {
            self.output.fileHandleForReading.readabilityHandler = nil
            try? self.input.fileHandleForWriting.close()
        }
    }
}

final class LocalScheme: NSObject, WKURLSchemeHandler {
    let resources: URL
    let backend: Backend
    // All access and WKURLSchemeTask callbacks stay on the main thread. Once WebKit
    // calls stop, the task is removed before any queued chunk can call it again.
    private var active: Set<ObjectIdentifier> = []
    private(set) var mediaRequests = 0
    private(set) var rangeRequests = 0
    private(set) var streamedBytes = 0
    init(resources: URL, backend: Backend) { self.resources = resources; self.backend = backend }

    func webView(_ webView: WKWebView, start task: WKURLSchemeTask) {
        let id = ObjectIdentifier(task)
        active.insert(id)
        guard let url = task.request.url, url.scheme == "filmapp", url.host == "app" else {
            fail(task, NativeFailure(message: "Unsupported application resource.")); return
        }
        if url.path == "/media" {
            mediaRequests += 1
            backend.request(operation: "media", body: ["url": url.absoluteString]) { [weak self] result in
                guard let self, self.active.contains(id) else { return }
                do {
                    guard let value = try result.get() as? [String: Any],
                          let path = value["path"] as? String,
                          let size = value["size"] as? Int,
                          let mime = value["mime"] as? String else {
                        throw NativeFailure(message: "Invalid media response.")
                    }
                    self.stream(task, file: URL(fileURLWithPath: path), size: size, mime: mime)
                } catch { self.fail(task, error) }
            }
            return
        }
        let files = ["/": "index.html", "/index.html": "index.html", "/app.js": "app.js",
                     "/desktop.js": "desktop.js", "/token-usage.js": "token-usage.js", "/chats.js": "chats.js", "/chats.css": "chats.css", "/reference.js": "reference.js", "/style.css": "style.css", "/music.js": "music.js",
                     "/music.css": "music.css", "/advanced.js": "advanced.js", "/advanced.css": "advanced.css", "/quickstart.js": "quickstart.js", "/quickstart.css": "quickstart.css", "/assistant.js": "assistant.js", "/assistant.css": "assistant.css", "/enhance.js": "enhance.js", "/enhance.css": "enhance.css",
                     "/moments.js": "moments.js", "/moments.css": "moments.css", "/clipfx.js": "clipfx.js", "/clipfx.css": "clipfx.css", "/theme.css": "theme.css"]
        guard let name = files[url.path] else { fail(task, NativeFailure(message: "Resource not found.")); return }
        do {
            let file = resources.appendingPathComponent("app/web/" + name)
            let data = try Data(contentsOf: file)
            let mime = name.hasSuffix(".js") ? "application/javascript" : name.hasSuffix(".css") ? "text/css" : "text/html"
            let response = HTTPURLResponse(url: url, statusCode: 200, httpVersion: "HTTP/1.1", headerFields: [
                "Content-Type": mime + "; charset=utf-8", "Content-Length": String(data.count),
                "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store",
                "Content-Security-Policy": "default-src 'self' filmapp:; script-src 'self' filmapp:; style-src 'self' 'unsafe-inline' filmapp:; img-src 'self' filmapp: data: blob:; media-src 'self' filmapp: blob:; connect-src 'none'; frame-src 'none'; base-uri 'none'; form-action 'self' filmapp:"
            ])!
            task.didReceive(response); task.didReceive(data); task.didFinish(); active.remove(id)
        } catch { fail(task, error) }
    }

    private func stream(_ task: WKURLSchemeTask, file: URL, size: Int, mime: String) {
        let id = ObjectIdentifier(task)
        guard active.contains(id), let url = task.request.url else { return }
        var start = 0, end = max(0, size - 1), status = 200
        if let range = task.request.value(forHTTPHeaderField: "Range") {
            rangeRequests += 1
            let fields = range.hasPrefix("bytes=") ? String(range.dropFirst(6)).split(separator: "-", omittingEmptySubsequences: false) : []
            guard fields.count == 2, !range.contains(",") else { fail(task, NativeFailure(message: "Unsupported media range.")); return }
            if fields[0].isEmpty, let suffix = Int(fields[1]), suffix > 0 { start = max(0, size - suffix) }
            else if let first = Int(fields[0]) {
                start = first
                if !fields[1].isEmpty {
                    guard let last = Int(fields[1]) else { fail(task, NativeFailure(message: "Invalid media range.")); return }
                    end = min(end, last)
                }
            } else { fail(task, NativeFailure(message: "Invalid media range.")); return }
            status = 206
        }
        guard size > 0, start >= 0, start <= end, start < size else {
            let response = HTTPURLResponse(url: url, statusCode: 416, httpVersion: "HTTP/1.1",
                                           headerFields: ["Content-Range": "bytes */\(size)", "Content-Length": "0"])!
            task.didReceive(response); task.didFinish(); active.remove(id); return
        }
        let length = end - start + 1
        var headers = ["Content-Type": mime, "Content-Length": String(length), "Accept-Ranges": "bytes",
                       "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"]
        if status == 206 { headers["Content-Range"] = "bytes \(start)-\(end)/\(size)" }
        task.didReceive(HTTPURLResponse(url: url, statusCode: status, httpVersion: "HTTP/1.1", headerFields: headers)!)
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            guard let self else { return }
            do {
                let handle = try FileHandle(forReadingFrom: file)
                defer { try? handle.close() }
                try handle.seek(toOffset: UInt64(start))
                var remaining = length
                while remaining > 0 {
                    var alive = false
                    DispatchQueue.main.sync { alive = self.active.contains(id) }
                    if !alive { return }
                    guard let bytes = try handle.read(upToCount: min(64 * 1024, remaining)), !bytes.isEmpty else {
                        throw NativeFailure(message: "Media read was incomplete.")
                    }
                    remaining -= bytes.count
                    DispatchQueue.main.sync {
                        if self.active.contains(id) { task.didReceive(bytes); self.streamedBytes += bytes.count }
                    }
                }
                DispatchQueue.main.async {
                    if self.active.remove(id) != nil { task.didFinish() }
                }
            } catch { DispatchQueue.main.async { self.fail(task, error) } }
        }
    }

    private func fail(_ task: WKURLSchemeTask, _ error: Error) {
        if active.remove(ObjectIdentifier(task)) != nil { task.didFailWithError(error) }
    }
    func webView(_ webView: WKWebView, stop task: WKURLSchemeTask) { active.remove(ObjectIdentifier(task)) }
}

final class NativeWebView: WKWebView {
    var onFilesDropped: (([URL], CGPoint) -> Void)?
    var onPromisesDropped: (([NSFilePromiseReceiver], CGPoint) -> Void)?
    var onUnsupportedDrop: (() -> Void)?
    var importReport: NativeImportReport?
    private var reportedSequence: Int?
    private var reportedStages: Set<String> = []
    private func promises(_ sender: NSDraggingInfo) -> [NSFilePromiseReceiver] {
        sender.draggingPasteboard.readObjects(forClasses: [NSFilePromiseReceiver.self], options: nil) as? [NSFilePromiseReceiver] ?? []
    }
    private func fileURLs(_ sender: NSDraggingInfo) -> [URL] {
        sender.draggingPasteboard.readObjects(forClasses: [NSURL.self], options: [.urlReadingFileURLsOnly: true]) as? [URL] ?? []
    }
    private func nativeOperation(_ sender: NSDraggingInfo) -> NSDragOperation? {
        let pasteboard = sender.draggingPasteboard
        guard pasteboard.canReadObject(forClasses: [NSFilePromiseReceiver.self], options: nil)
                || pasteboard.canReadObject(forClasses: [NSURL.self], options: [.urlReadingFileURLsOnly: true]) else { return nil }
        return sender.draggingSourceOperationMask.contains(.copy) ? .copy : []
    }
    private func reportDrag(_ stage: String, _ sender: NSDraggingInfo) {
        guard let report = importReport else { return }
        if reportedSequence != sender.draggingSequenceNumber {
            reportedSequence = sender.draggingSequenceNumber; reportedStages.removeAll()
        }
        guard reportedStages.insert(stage).inserted else { return }
        report.record("drag-" + stage, ["sequence": sender.draggingSequenceNumber,
                                      "external": sender.draggingSource == nil,
                                      "sourceOperationMask": sender.draggingSourceOperationMask.rawValue,
                                      "nativeCopySupported": nativeOperation(sender) == .copy,
                                      "advertisedTypes": (sender.draggingPasteboard.types ?? []).prefix(100).map { $0.rawValue }])
    }
    override func draggingEntered(_ sender: NSDraggingInfo) -> NSDragOperation {
        reportDrag("entered", sender)
        if let operation = nativeOperation(sender) { return operation }
        return super.draggingEntered(sender)
    }
    override func draggingUpdated(_ sender: NSDraggingInfo) -> NSDragOperation {
        reportDrag("updated", sender)
        // Native drags do not initialize WebKit's HTML drag state in entered.
        // Keep ownership here so WebKit cannot replace .copy with its operation.
        if let operation = nativeOperation(sender) { return operation }
        return super.draggingUpdated(sender)
    }
    override func prepareForDragOperation(_ sender: NSDraggingInfo) -> Bool {
        reportDrag("prepared", sender)
        if let operation = nativeOperation(sender) { return operation == .copy }
        return super.prepareForDragOperation(sender)
    }
    override func performDragOperation(_ sender: NSDraggingInfo) -> Bool {
        reportDrag("performed", sender)
        if let operation = nativeOperation(sender), operation != .copy { return false }
        let point = convert(sender.draggingLocation, from: nil)
        let location = CGPoint(x: point.x, y: isFlipped ? point.y : bounds.height - point.y)
        // Photos can advertise a JPEG poster alongside its promised movie.
        // Receive the file promise before considering any URL or WebKit fallback.
        let promised = promises(sender)
        if !promised.isEmpty {
            importReport?.record("drop-route", ["route": "file-promises", "count": promised.count,
                                                "receiverFileTypes": promised.prefix(200).map { Array($0.fileTypes.prefix(100)) }])
            onPromisesDropped?(promised, location); return true
        }
        let urls = fileURLs(sender)
        if !urls.isEmpty {
            importReport?.record("drop-route", ["route": "file-urls", "count": urls.count])
            onFilesDropped?(urls, location); return true
        }
        if sender.draggingSource == nil {
            importReport?.record("drop-route", ["route": "unsupported-preview"])
            onUnsupportedDrop?(); return false
        }
        return super.performDragOperation(sender)
    }
}

final class Application: NSObject, NSApplicationDelegate, WKScriptMessageHandler, WKNavigationDelegate, WKUIDelegate, NSWindowDelegate {
    let backend = Backend()
    var window: NSWindow!
    var webView: NativeWebView!
    var scheme: LocalScheme!
    var terminating = false
    var ready = false
    var smokeStarted = false
    var workspace = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Movies/FilmEditor").path
    var initialProject: String?
    var smokeScript: String?
    var smokeReport: String?
    var importReport: NativeImportReport?
    var smokeExit = false
    var launchErrors: [String] = []
    var navigationGeneration = 0
    var photosPicker: PhotosMediaPicker?
    var importDirectories: [URL: NativeImportCancellation] = [:]
    var currentProject: String {
        URLComponents(url: webView.url ?? URL(string: "filmapp://app/")!, resolvingAgainstBaseURL: false)?.queryItems?.first(where: { $0.name == "project" })?.value ?? "legacy"
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        let args = CommandLine.arguments
        for index in args.indices {
            if index + 1 < args.count {
                if args[index] == "--workspace" { workspace = args[index + 1] }
                if args[index] == "--project" { initialProject = args[index + 1] }
                if args[index] == "--smoke-script" { smokeScript = args[index + 1] }
                if args[index] == "--smoke-report" { smokeReport = args[index + 1] }
                if args[index] == "--import-report" {
                    do { importReport = try NativeImportReport(path: args[index + 1]) }
                    catch { launchErrors.append(error.localizedDescription) }
                }
            }
            if args[index] == "--smoke-exit" { smokeExit = true }
        }
        guard let resources = Bundle.main.resourceURL else { return }
        NSApp.setActivationPolicy(.regular)
        NSApp.appearance = NSAppearance(named: .darkAqua)
        let configuration = WKWebViewConfiguration()
        configuration.mediaTypesRequiringUserActionForPlayback = []
        configuration.preferences.javaScriptCanOpenWindowsAutomatically = false
        configuration.userContentController.add(self, name: "film")
        scheme = LocalScheme(resources: resources, backend: backend)
        configuration.setURLSchemeHandler(scheme, forURLScheme: "filmapp")
        webView = NativeWebView(frame: .zero, configuration: configuration)
        webView.importReport = importReport
        importReport?.record("import-report-started")
        webView.navigationDelegate = self; webView.uiDelegate = self
        webView.registerForDraggedTypes([.fileURL] + NSFilePromiseReceiver.readableDraggedTypes.map { NSPasteboard.PasteboardType($0) })
        webView.onFilesDropped = { [weak self] urls, point in self?.importURLs(urls, point: point) }
        webView.onPromisesDropped = { [weak self] receivers, point in self?.importPromises(receivers, point: point) }
        webView.onUnsupportedDrop = { [weak self] in self?.showError("This drag supplied a preview rather than a media file. In Photos, choose File > Export > Export Unmodified Original, then import the exported movie into FilmEditor.") }
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1320, height: 850),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false)
        window.title = "FilmEditor"; window.minSize = NSSize(width: 980, height: 640)
        window.contentView = webView; window.delegate = self
        window.center(); window.setFrameAutosaveName("FilmEditorMainWindow")
        menu()
        window.makeKeyAndOrderFront(nil); NSApp.activate(ignoringOtherApps: true)
        webView.loadHTMLString("<html><body style='background:#14171c;color:#eef1f5;font:16px system-ui;padding:40px'>Starting FilmEditor…</body></html>", baseURL: nil)
        backend.onReady = { [weak self] in
            guard let self else { return }; self.ready = true
            var components = URLComponents(string: "filmapp://app/")!
            if let project = self.initialProject { components.queryItems = [URLQueryItem(name: "project", value: project)] }
            self.webView.load(URLRequest(url: components.url!))
        }
        backend.onExit = { [weak self] status in
            guard let self, !self.terminating else { return }
            self.showError("FilmEditor’s backend exited (\(status)). See the workspace .film/desktop.log for details.")
        }
        do { try backend.launch(resources: resources, workspace: workspace) }
        catch { showError(error.localizedDescription) }
    }

    func resolve(_ id: String, _ result: Result<Any, Error>) {
        let value: [Any]
        switch result {
        case .success(let data): value = [id, data, NSNull()]
        case .failure(let error): value = [id, NSNull(), error.localizedDescription]
        }
        guard let data = try? JSONSerialization.data(withJSONObject: value), let literal = String(data: data, encoding: .utf8) else { return }
        webView.evaluateJavaScript("window.FilmDesktop?._resolve(..." + literal + ")", completionHandler: nil)
    }

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard message.frameInfo.isMainFrame, message.frameInfo.securityOrigin.protocol == "filmapp",
              message.frameInfo.securityOrigin.host == "app", webView.url?.scheme == "filmapp", webView.url?.host == "app",
              let senderURL = message.frameInfo.request.url, senderURL.scheme == "filmapp", senderURL.host == "app",
              let value = message.body as? [String: Any], let action = value["action"] as? String else { return }
        let senderProject = URLComponents(url: senderURL, resolvingAgainstBaseURL: false)?.queryItems?.first(where: { $0.name == "project" })?.value ?? "legacy"
        let id = value["id"] as? String ?? ""
        let body = value["body"] as? [String: Any] ?? [:]
        switch action {
        case "api":
            guard let route = body["route"] as? String, route.hasPrefix("/api/"), !route.contains(":") else {
                resolve(id, .failure(NativeFailure(message: "Invalid editor route."))); return
            }
            backend.request(project: senderProject, body: body, route: route) { [weak self] in self?.resolve(id, $0) }
        case "importDialog": importDialog(id: id, kind: body["kind"] as? String ?? "footage", project: senderProject)
        case "photosDialog": importPhotos(id: id, kind: body["kind"] as? String ?? "footage", project: senderProject, route: "photos-button")
        case "upload": backend.request(operation: "upload", project: senderProject, body: body) { [weak self] in self?.resolve(id, $0) }
        case "falKey": backend.request(operation: "falKey", project: senderProject, body: body) { [weak self] in self?.resolve(id, $0) }
        case "cancelUploads": backend.request(operation: "cancelUploads", project: senderProject) { [weak self] in self?.resolve(id, $0) }
        case "saveMedia": saveMedia(id: id, body: body)
        case "revealWorkspace":
            backend.request(operation: "workspace", project: senderProject) { [weak self] result in
                if case .success(let value) = result, let data = value as? [String: Any], let path = data["path"] as? String {
                    NSWorkspace.shared.open(URL(fileURLWithPath: path)); self?.resolve(id, .success(["opened": true]))
                } else { self?.resolve(id, result) }
            }
        case "smokeComplete": if smokeReport != nil { finishSmoke(body) }
        default: resolve(id, .failure(NativeFailure(message: "Unsupported native action.")))
        }
    }

    private func importDialog(id: String, kind: String, project: String) {
        guard project != "legacy" || webView.url?.query?.contains("project=") == true else {
            resolve(id, .failure(NativeFailure(message: "Open a project before importing media."))); return
        }
        let panel = NSOpenPanel(); panel.title = "Import media into FilmEditor"
        let trace = UUID().uuidString
        importReport?.record("import-started", ["import": trace, "route": "file-panel"])
        panel.canChooseDirectories = false; panel.allowsMultipleSelection = true
        let extensions = ["mp4", "mov", "m4v", "mkv", "webm", "avi", "mts", "mxf", "wav", "mp3", "m4a", "flac", "aac", "ogg", "opus", "aif", "aiff", "wma", "alac", "png", "jpg", "jpeg", "webp", "heic", "heif", "cube", "srt", "vtt"]
        panel.allowedContentTypes = extensions.compactMap { UTType(filenameExtension: $0) }
        let photos = NSButton(title: "Choose from Photos…", target: self, action: #selector(choosePhotosFromOpenPanel(_:)))
        panel.accessoryView = photos
        panel.isAccessoryViewDisclosed = true
        photos.identifier = NSUserInterfaceItemIdentifier(id)
        photos.toolTip = "Select videos and pictures directly from your Photos library"
        panel.beginSheetModal(for: window) { [weak self] response in
            guard let self else { return }
            if response == .continue { self.importPhotos(id: id, kind: kind, project: project, route: "file-panel-photos"); return }
            if response != .OK {
                self.importReport?.record("import-cancelled", ["import": trace]); self.resolve(id, .success([])); return
            }
            if let report = self.importReport { report.record("files-selected", ["import": trace, "files": NativeImportReport.files(panel.urls)]) }
            self.backend.request(operation: "import", project: project,
                                 body: ["paths": panel.urls.map(\.path), "kind": kind]) {
                self.reportImportResult($0, trace: trace); self.resolve(id, $0)
            }
        }
    }

    @objc private func choosePhotosFromOpenPanel(_ sender: NSButton) {
        guard let panel = sender.window as? NSOpenPanel else { return }
        panel.orderOut(nil); window.endSheet(panel, returnCode: .continue)
    }

    private func importStatus(_ message: String, busy: Bool) {
        guard let data = try? JSONSerialization.data(withJSONObject: ["message": message, "busy": busy]),
              let literal = String(data: data, encoding: .utf8) else { return }
        webView.evaluateJavaScript("window.dispatchEvent(new CustomEvent('filmeditor-native-import-status',{detail:" + literal + "}))", completionHandler: nil)
    }

    private func reportImportResult(_ result: Result<Any, Error>, trace: String) {
        guard let report = importReport else { return }
        switch result {
        case .success(let value):
            let assets = value as? [[String: Any]] ?? []
            report.record("import-completed", ["import": trace, "count": assets.count,
                                                "assets": assets.prefix(200).map { asset -> [String: Any] in
                var metadata: [String: Any] = [:]
                for key in ["id", "name", "kind", "type", "mime", "bytes"] {
                    if let value = asset[key] { metadata[key] = value }
                }
                return metadata
            }])
        case .failure(let error):
            report.record("import-failed", ["import": trace, "errorType": String(reflecting: type(of: error))])
        }
    }

    private func importPhotos(id: String? = nil, kind: String = "footage", project: String? = nil, route: String = "menu") {
        func reject(_ message: String) {
            if let id { resolve(id, .failure(NativeFailure(message: message))) } else { showError(message) }
        }
        guard webView.url?.query?.contains("project=") == true else { reject("Open a project before importing media."); return }
        guard photosPicker == nil else { reject("The Photos picker is already open."); return }
        let trace = UUID().uuidString
        importReport?.record("import-started", ["import": trace, "route": route])
        let project = project ?? currentProject, generation = navigationGeneration
        photosPicker = PhotosMediaPicker(parent: window, report: importReport) { [weak self] providers in
            guard let self else { return }; self.photosPicker = nil
            self.importReport?.record("picker-selection", ["import": trace, "count": providers.count,
                                                           "providers": providers.prefix(200).map { provider -> [String: Any] in
                ["advertisedTypes": Array(provider.registeredTypeIdentifiers.prefix(100)),
                 "requestedType": NativeMediaFiles.preferredType(provider) ?? "unsupported"]
            }])
            if providers.isEmpty {
                self.importReport?.record("import-cancelled", ["import": trace])
                if let id { self.resolve(id, .success([])) }; return
            }
            self.receiveMedia(project: project, generation: generation, kind: kind, id: id, point: nil,
                              message: "Receiving \(providers.count) selected files from Photos…", trace: trace) { directory, cancellation, done in
                NativeMediaFiles.receiveProviders(providers, into: directory, cancellation: cancellation, completion: done)
            }
        }
        photosPicker?.present()
    }

    private func importPromises(_ receivers: [NSFilePromiseReceiver], point: CGPoint) {
        guard webView.url?.query?.contains("project=") == true else { showError("Open a project before importing media."); return }
        let project = currentProject, generation = navigationGeneration
        let trace = UUID().uuidString
        let selectedKind = NativeImportKind()
        importReport?.record("import-started", ["import": trace, "route": "drop-promises", "count": receivers.count,
                                              "receiverFileTypes": receivers.prefix(200).map { Array($0.fileTypes.prefix(100)) }])
        webView.evaluateJavaScript("document.getElementById('import-kind')?.value || 'footage'") { kind, _ in
            selectedKind.complete(kind as? String ?? "footage")
        }
        // Negotiate while performDragOperation is still active. Only the later
        // backend import waits for the asynchronous UI metadata above.
        receiveMedia(project: project, generation: generation, kind: "footage", id: nil, point: point,
                     message: "Receiving \(receivers.count) files from Photos or another app…", trace: trace,
                     selectedKind: selectedKind) { directory, _, done in
            NativeMediaFiles.receivePromises(receivers, into: directory, report: importReport, trace: trace, completion: done)
        }
    }

    private func receiveMedia(project: String, generation: Int, kind: String, id: String?, point: CGPoint?, message: String, trace: String,
                              selectedKind: NativeImportKind? = nil,
                              receive: (URL, NativeImportCancellation, @escaping (Result<[URL], Error>) -> Void) -> Void) {
        let report = importReport
        guard !terminating, generation == navigationGeneration, project == currentProject else {
            report?.record("import-ignored", ["import": trace, "stage": "before-receive",
                                             "terminating": terminating, "generationMatches": generation == navigationGeneration,
                                             "projectMatches": project == currentProject])
            return
        }
        do {
            let directory = try NativeMediaFiles.stagingDirectory(), cancellation = NativeImportCancellation()
            importDirectories[directory] = cancellation
            importStatus(message, busy: true)
            report?.record("receive-started", ["import": trace])
            receive(directory, cancellation) { [weak self] result in
                if let report {
                    switch result {
                    case .success(let urls): report.record("receive-finished", ["import": trace, "files": NativeImportReport.files(urls)])
                    case .failure(let error): report.record("receive-failed", ["import": trace, "errorType": String(reflecting: type(of: error))])
                    }
                }
                DispatchQueue.main.async {
                    guard let self else {
                        report?.record("import-ignored", ["import": trace, "stage": "after-receive", "applicationReleased": true])
                        try? FileManager.default.removeItem(at: directory); return
                    }
                    func clean() { try? FileManager.default.removeItem(at: directory); self.importDirectories.removeValue(forKey: directory) }
                    guard !self.terminating, !cancellation.isCancelled, generation == self.navigationGeneration, project == self.currentProject else {
                        report?.record("import-ignored", ["import": trace, "stage": "after-receive",
                                                         "terminating": self.terminating, "cancelled": cancellation.isCancelled,
                                                         "generationMatches": generation == self.navigationGeneration,
                                                         "projectMatches": project == self.currentProject])
                        clean(); return
                    }
                    do {
                        let urls = try result.get()
                        guard urls.count <= 200 else { throw NativeFailure(message: "Import up to 200 files at a time.") }
                        if let report = self.importReport { report.record("files-received", ["import": trace, "files": NativeImportReport.files(urls)]) }
                        func importFiles(_ resolvedKind: String) {
                            guard !self.terminating, !cancellation.isCancelled, generation == self.navigationGeneration, project == self.currentProject else {
                                report?.record("import-ignored", ["import": trace, "stage": "before-backend",
                                                                 "terminating": self.terminating, "cancelled": cancellation.isCancelled,
                                                                 "generationMatches": generation == self.navigationGeneration,
                                                                 "projectMatches": project == self.currentProject])
                                clean(); return
                            }
                            self.importStatus("Importing \(urls.count) media files…", busy: true)
                            self.backend.request(operation: "import", project: project, body: ["paths": urls.map(\.path), "kind": resolvedKind]) { result in
                                defer { clean() }
                                self.reportImportResult(result, trace: trace)
                                guard !self.terminating, generation == self.navigationGeneration, project == self.currentProject else {
                                    report?.record("import-ignored", ["import": trace, "stage": "after-backend",
                                                                     "terminating": self.terminating, "generationMatches": generation == self.navigationGeneration,
                                                                     "projectMatches": project == self.currentProject])
                                    return
                                }
                                self.importStatus("", busy: false)
                                if let id { self.resolve(id, result) }
                                else {
                                    do { self.dispatchImported(try result.get(), point: point) }
                                    catch { self.showError(error.localizedDescription) }
                                }
                            }
                        }
                        if let selectedKind { selectedKind.whenReady(importFiles) } else { importFiles(kind) }
                    } catch {
                        self.reportImportResult(.failure(error), trace: trace)
                        clean(); self.importStatus("", busy: false)
                        if let id { self.resolve(id, .failure(error)) } else { self.showError(error.localizedDescription) }
                    }
                }
            }
        } catch {
            reportImportResult(.failure(error), trace: trace)
            if let id { resolve(id, .failure(error)) } else { showError(error.localizedDescription) }
        }
    }

    private func dispatchImported(_ assets: Any, point: CGPoint?) {
        var detail: [String: Any] = ["assets": assets]
        if let point { detail["x"] = point.x; detail["y"] = point.y }
        guard let data = try? JSONSerialization.data(withJSONObject: detail), let literal = String(data: data, encoding: .utf8) else { return }
        webView.evaluateJavaScript("window.dispatchEvent(new CustomEvent('filmeditor-native-drop',{detail:" + literal + "}))", completionHandler: nil)
    }

    private func importURLs(_ urls: [URL], point: CGPoint) {
        guard webView.url?.query?.contains("project=") == true else { showError("Open a project before importing media."); return }
        let project = currentProject
        let generation = navigationGeneration
        let trace = UUID().uuidString
        if let report = importReport { report.record("import-started", ["import": trace, "route": "drop-file-urls", "files": NativeImportReport.files(urls)]) }
        webView.evaluateJavaScript("document.getElementById('import-kind')?.value || 'footage'") { [weak self] kind, _ in
            guard let self else { return }
            self.backend.request(operation: "import", project: project,
                                 body: ["paths": urls.map(\.path), "kind": kind as? String ?? "footage"]) { result in
                self.reportImportResult(result, trace: trace)
                do {
                    let assets = try result.get()
                    guard self.navigationGeneration == generation, self.currentProject == project else { return }
                    self.dispatchImported(assets, point: point)
                } catch { self.showError(error.localizedDescription) }
            }
        }
    }

    private func saveMedia(id: String, body: [String: Any]) {
        guard let url = body["url"] as? String else { resolve(id, .failure(NativeFailure(message: "Select a completed export."))); return }
        backend.request(operation: "media", body: ["url": url]) { [weak self] result in
            guard let self else { return }
            do {
                guard let value = try result.get() as? [String: Any], let path = value["path"] as? String else {
                    throw NativeFailure(message: "Export is unavailable.")
                }
                let source = URL(fileURLWithPath: path)
                let panel = NSSavePanel(); panel.title = "Save rendered file"
                panel.nameFieldStringValue = (body["name"] as? String).map { URL(fileURLWithPath: $0).lastPathComponent } ?? source.lastPathComponent
                if let type = UTType(filenameExtension: source.pathExtension) { panel.allowedContentTypes = [type] }
                panel.beginSheetModal(for: self.window) { response in
                    guard response == .OK, let destination = panel.url else { self.resolve(id, .success(["cancelled": true])); return }
                    if destination.standardizedFileURL == source.standardizedFileURL { self.resolve(id, .success(["saved": true])); return }
                    DispatchQueue.global(qos: .userInitiated).async {
                        do {
                            let temp = destination.deletingLastPathComponent().appendingPathComponent(".filmeditor-" + UUID().uuidString)
                            defer { try? FileManager.default.removeItem(at: temp) }
                            try FileManager.default.copyItem(at: source, to: temp)
                            if FileManager.default.fileExists(atPath: destination.path) {
                                _ = try FileManager.default.replaceItemAt(destination, withItemAt: temp)
                            } else { try FileManager.default.moveItem(at: temp, to: destination) }
                            DispatchQueue.main.async { self.resolve(id, .success(["saved": true, "path": destination.path])) }
                        } catch { DispatchQueue.main.async { self.resolve(id, .failure(error)) } }
                    }
                }
            } catch { self.resolve(id, .failure(error)) }
        }
    }

    func webView(_ view: WKWebView, decidePolicyFor navigationAction: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        guard let url = navigationAction.request.url else { decisionHandler(.cancel); return }
        if url.absoluteString == "about:blank" { decisionHandler(.allow); return }
        decisionHandler(url.scheme == "filmapp" && url.host == "app" ? .allow : .cancel)
    }
    func webView(_ view: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for navigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? { nil }
    func webView(_ view: WKWebView, didFinish navigation: WKNavigation!) {
        window.title = view.title ?? "FilmEditor"
        if ready, view.url?.scheme == "filmapp" {
            let selected = URLComponents(url: view.url!, resolvingAgainstBaseURL: false)?.queryItems?.first(where: { $0.name == "project" })?.value
            backend.request(operation: "selectProject", body: ["selected": selected as Any? ?? NSNull(), "sequence": navigationGeneration * 2 + 1]) { _ in }
        }
        guard ready, !smokeStarted, let smokeScript, view.url?.scheme == "filmapp" else { return }
        smokeStarted = true
        do {
            let script = try String(contentsOfFile: smokeScript, encoding: .utf8)
            view.evaluateJavaScript(script + "\n;void 0;") { [weak self] _, error in
                if let error { self?.finishSmoke(["passed": false, "error": error.localizedDescription]) }
            }
        } catch { finishSmoke(["passed": false, "error": error.localizedDescription]) }
    }
    func webView(_ view: WKWebView, didStartProvisionalNavigation navigation: WKNavigation!) {
        navigationGeneration += 1
        if ready { backend.request(operation: "selectProject", body: ["selected": NSNull(), "sequence": navigationGeneration * 2]) { _ in } }
        for cancellation in importDirectories.values { cancellation.cancel() }
    }
    func webView(_ view: WKWebView, didFail navigation: WKNavigation!, withError error: Error) { launchErrors.append(error.localizedDescription) }

    func finishSmoke(_ value: [String: Any]) {
        guard let smokeReport else { return }
        var report = value
        report["native"] = true; report["transport"] = "stdio+unix"; report["urlScheme"] = webView.url?.scheme ?? ""
        report["mediaRequests"] = scheme.mediaRequests; report["rangeRequests"] = scheme.rangeRequests
        report["streamedBytes"] = scheme.streamedBytes; report["navigationErrors"] = launchErrors
        let target = URL(fileURLWithPath: smokeReport)
        webView.takeSnapshot(with: nil) { [weak self] image, error in
            guard let self else { return }
            if let image, let tiff = image.tiffRepresentation, let bitmap = NSBitmapImageRep(data: tiff),
               let png = bitmap.representation(using: .png, properties: [:]) {
                try? png.write(to: target.deletingPathExtension().appendingPathExtension("png"))
            }
            if let error { report["snapshotError"] = error.localizedDescription }
            if !JSONSerialization.isValidJSONObject(report) {
                report = ["passed": false, "native": true,
                          "error": "Smoke report contains a non-JSON value; normalize nonfinite numbers before reporting."]
            }
            if let data = try? JSONSerialization.data(withJSONObject: report, options: [.prettyPrinted, .sortedKeys]) {
                try? data.write(to: target, options: .atomic)
            }
            if self.smokeExit { NSApp.terminate(nil) }
        }
    }

    private func showError(_ message: String) {
        launchErrors.append(message)
        if smokeReport != nil { finishSmoke(["passed": false, "error": message]); return }
        let alert = NSAlert(); alert.messageText = "FilmEditor"; alert.informativeText = message
        alert.beginSheetModal(for: window, completionHandler: nil)
    }
    @objc func clickMenu(_ sender: NSMenuItem) {
        guard let identifier = sender.representedObject as? String else { return }
        if identifier == "workspace" { webView.evaluateJavaScript("window.FilmDesktop.revealWorkspace()", completionHandler: nil) }
        else if identifier == "photos" { importPhotos() }
        else if identifier == "library" { webView.load(URLRequest(url: URL(string: "filmapp://app/")!)) }
        else {
            let data = try! JSONSerialization.data(withJSONObject: [identifier])
            let literal = String(data: data, encoding: .utf8)!
            let script = "(() => { const id=" + literal + "[0], a=document.activeElement, typing=a?.isContentEditable || ['INPUT','TEXTAREA','SELECT'].includes(a?.tagName); if(typing && ['undo','redo'].includes(id)) { document.execCommand(id); return; } if(typing && ['split','duplicate','delete-clip'].includes(id)) return; document.getElementById(id)?.click(); })()"
            webView.evaluateJavaScript(script, completionHandler: nil)
        }
    }
    private func menu() {
        let bar = NSMenu(); NSApp.mainMenu = bar
        let appItem = NSMenuItem(); bar.addItem(appItem); let appMenu = NSMenu(); appItem.submenu = appMenu
        appMenu.addItem(withTitle: "About FilmEditor", action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
        appMenu.addItem(.separator()); appMenu.addItem(withTitle: "Hide FilmEditor", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        appMenu.addItem(withTitle: "Quit FilmEditor", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        func group(_ title: String, _ items: [(String, String, String)]) {
            let root = NSMenuItem(); bar.addItem(root); let submenu = NSMenu(title: title); root.submenu = submenu
            for (label, key, identifier) in items {
                let item = NSMenuItem(title: label, action: #selector(clickMenu(_:)), keyEquivalent: key)
                item.target = self; item.representedObject = identifier; submenu.addItem(item)
            }
        }
        group("File", [("Projects…", "o", "library"), ("New Project…", "n", "create-project"),
                       ("Import Media…", "i", "import-top"), ("Export Timeline…", "e", "export-top"),
                       ("Import from Photos…", "", "photos"),
                       ("Show Workspace in Finder", "", "workspace")])
        group("Edit", [("Undo", "z", "undo"), ("Redo", "Z", "redo"), ("Split Clip at Playhead", "k", "split"),
                       ("Duplicate Clip", "d", "duplicate"), ("Delete Selected Clip", "", "delete-clip")])
        if let edit = bar.items.last?.submenu {
            edit.addItem(.separator())
            for (title, selector, key) in [("Cut", "cut:", "x"), ("Copy", "copy:", "c"), ("Paste", "paste:", "v"), ("Select All", "selectAll:", "a")] {
                edit.addItem(withTitle: title, action: Selector(selector), keyEquivalent: key)
            }
        }
        group("View", [("Render Queue…", "", "render-status"), ("Inspector", "", "toggle-inspector"),
                       ("Engine Tools…", "", "advanced-tools"), ("Diagnostics…", "", "show-diagnostics")])
        let windowItem = NSMenuItem(); bar.addItem(windowItem); let windowMenu = NSMenu(title: "Window"); windowItem.submenu = windowMenu
        windowMenu.addItem(withTitle: "Minimize", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        NSApp.windowsMenu = windowMenu
    }
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        if terminating { return .terminateNow }
        terminating = true
        for cancellation in importDirectories.values { cancellation.cancel() }
        let directories = Array(importDirectories.keys)
        backend.shutdown()
        DispatchQueue.global().async {
            let deadline = Date().addingTimeInterval(10)
            while self.backend.process.isRunning && Date() < deadline { Thread.sleep(forTimeInterval: 0.05) }
            if self.backend.process.isRunning { self.backend.process.terminate() }
            for directory in directories { try? FileManager.default.removeItem(at: directory) }
            self.importReport?.flush()
            DispatchQueue.main.async { NSApp.reply(toApplicationShouldTerminate: true) }
        }
        return .terminateLater
    }
    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        window.makeKeyAndOrderFront(nil); return true
    }
}
