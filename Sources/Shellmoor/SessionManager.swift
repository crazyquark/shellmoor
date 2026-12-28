import Foundation
import Observation
import UIKit

@Observable
final class SessionManager {
    var sessions: [SSHSession] = []

    func open(_ host: Host, store: Store) -> SSHSession {
        let s = SSHSession(host: host, store: store)
        s.onEnded = { [weak self, weak s] in
            guard let self, let s else { return }
            self.sessions.removeAll { $0.id == s.id }
        }
        s.onDropped = { [weak self, weak s] in
            guard let self, let s else { return }
            self.dropped(s)
        }
        sessions.append(s)
        s.connect()
        return s
    }

    /// Adds a session that never connects (App Store screenshot mode).
    func adoptDemo(host: Host, store: Store) -> SSHSession {
        let s = SSHSession(host: host, store: store)
        s.state = .connected
        sessions.append(s)
        return s
    }

    func session(_ id: UUID) -> SSHSession? { sessions.first { $0.id == id } }

    func close(_ session: SSHSession) {
        session.disconnect()
        sessions.removeAll { $0.id == session.id }
    }

    func refreshAppearance() { sessions.forEach { $0.applyAppearance() } }

    // MARK: Background

    @ObservationIgnored private var backgroundTask: UIBackgroundTaskIdentifier = .invalid
    /// Sessions that were live when the app left the foreground.
    @ObservationIgnored private var wereLive: Set<UUID> = []
    @ObservationIgnored private var inBackground = false
    @ObservationIgnored private var resumedAt = Date.distantPast

    /// Asks iOS for extra running time (about 30 seconds) so live sessions survive a quick
    /// trip to another app. After that iOS suspends us and the server may drop the connection.
    func didEnterBackground() {
        inBackground = true
        wereLive = Set(sessions.filter { $0.state.isLive }.map(\.id))
        guard !wereLive.isEmpty, backgroundTask == .invalid else { return }
        backgroundTask = UIApplication.shared.beginBackgroundTask(withName: "SSH sessions") { [weak self] in
            self?.endBackgroundTask()
        }
    }

    /// Reconnects sessions that dropped while the app was away.
    func didBecomeActive() {
        endBackgroundTask()
        inBackground = false
        resumedAt = Date()
        for s in sessions where wereLive.contains(s.id) && !s.state.isLive { s.reconnect() }
    }

    private func dropped(_ s: SSHSession) {
        guard wereLive.contains(s.id), !inBackground else { return }
        // A connection that died while suspended often only reports it right after we resume.
        if Date().timeIntervalSince(resumedAt) < 15 { s.reconnect() } else { wereLive.remove(s.id) }
    }

    private func endBackgroundTask() {
        guard backgroundTask != .invalid else { return }
        UIApplication.shared.endBackgroundTask(backgroundTask)
        backgroundTask = .invalid
    }
}
