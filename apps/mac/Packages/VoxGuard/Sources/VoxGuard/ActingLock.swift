import Foundation

/// One VoxOS acts on this Mac at a time (ADR-0030, MIGRATE A13). Two copies (the menu-bar app and a dev or eval
/// instance) typing into the same screen would fight over it. Each action with an effect claims an exclusive
/// `flock` on one file at a fixed path in the user's home, whatever `VOXOS_HOME` says; the executor gives it up
/// after a quiet spell. A copy that can't claim it refuses the action with `busy`. The kernel drops the lock when
/// the process exits, so a crash never leaves it held.
public final class ActingLock: @unchecked Sendable {
    public static var defaultPath: URL {
        FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/Application Support/VoxOS/acting.lock")
    }

    private let path: URL
    private let lock = NSLock()
    private var fd: Int32 = -1

    public init(path: URL = ActingLock.defaultPath) {
        self.path = path
    }

    deinit { release() }

    public var isHeld: Bool { lock.withLock { fd >= 0 } }

    /// Claims the lock (idempotent while held). False when another process holds it.
    public func tryClaim() -> Bool {
        lock.withLock {
            if fd >= 0 { return true }
            try? FileManager.default.createDirectory(
                at: path.deletingLastPathComponent(), withIntermediateDirectories: true)
            let f = open(path.path, O_RDWR | O_CREAT | O_CLOEXEC, 0o600)
            // Fail closed: without the lock file VoxOS can't know whether another copy is acting.
            guard f >= 0 else { return false }
            guard flock(f, LOCK_EX | LOCK_NB) == 0 else {
                close(f)
                return false
            }
            fd = f
            return true
        }
    }

    public func release() {
        lock.withLock {
            guard fd >= 0 else { return }
            flock(fd, LOCK_UN)
            close(fd)
            fd = -1
        }
    }
}
