//  Receiver.swift
//  The BLE peripheral that accepts files from the Linux sender.
//  The wire format is documented in btsend/protocol.py. Keep both in sync.

import Combine
import CoreBluetooth
import CryptoKit
import Foundation

final class Receiver: NSObject, ObservableObject, CBPeripheralManagerDelegate {
    static let serviceUUID = CBUUID(string: "7e1a0001-5b3c-4d8e-9f21-6a2b8c4d9e10")
    static let dataUUID    = CBUUID(string: "7e1a0002-5b3c-4d8e-9f21-6a2b8c4d9e10")
    static let statusUUID  = CBUUID(string: "7e1a0003-5b3c-4d8e-9f21-6a2b8c4d9e10")

    private static let headerSize = 42
    private static let maxNameBytes = 200
    private static let maxFileBytes = 10 * 1024 * 1024

    private enum Code: UInt8 {
        case done = 1, badHash, badHeader, tooLarge, saveFailed
    }

    @Published var state = "Starting Bluetooth..."
    @Published var progress = 0.0
    @Published var files: [URL] = []

    private var manager: CBPeripheralManager!
    private var statusCharacteristic: CBMutableCharacteristic!

    // State of the current transfer. All callbacks arrive on the main queue.
    private var owner: UUID?        // the one sender we are listening to
    private var buffer = Data()
    private var finished = false    // set after DONE or an error
    private var pendingStatus: Data?

    override init() {
        super.init()
        files = Self.savedFiles()
        manager = CBPeripheralManager(delegate: self, queue: nil)
    }

    // MARK: - Setup

    func peripheralManagerDidUpdateState(_ peripheral: CBPeripheralManager) {
        reset()
        switch peripheral.state {
        case .poweredOn:    publishService()
        case .poweredOff:   state = "Bluetooth is off. Turn it on."
        case .unauthorized: state = "Bluetooth permission denied. Allow it in Settings."
        case .unsupported:  state = "This device cannot act as a BLE peripheral."
        default:            state = "Waiting for Bluetooth..."
        }
    }

    private func publishService() {
        let data = CBMutableCharacteristic(
            type: Self.dataUUID, properties: [.write], value: nil, permissions: [.writeable])
        statusCharacteristic = CBMutableCharacteristic(
            type: Self.statusUUID, properties: [.notify], value: nil, permissions: [.readable])
        let service = CBMutableService(type: Self.serviceUUID, primary: true)
        service.characteristics = [data, statusCharacteristic]
        manager.removeAllServices()
        manager.add(service)
    }

    func peripheralManager(_ peripheral: CBPeripheralManager,
                           didAdd service: CBService, error: Error?) {
        if let error {
            state = "Could not publish service: \(error.localizedDescription)"
            return
        }
        peripheral.startAdvertising([
            CBAdvertisementDataServiceUUIDsKey: [Self.serviceUUID],
            CBAdvertisementDataLocalNameKey: "BTSend",
        ])
    }

    func peripheralManagerDidStartAdvertising(_ peripheral: CBPeripheralManager, error: Error?) {
        state = error.map { "Advertising failed: \($0.localizedDescription)" }
            ?? "Ready. Keep this screen open and send from Linux."
    }

    // MARK: - Connection handling

    func peripheralManager(_ peripheral: CBPeripheralManager, central: CBCentral,
                           didSubscribeTo characteristic: CBCharacteristic) {
        guard owner == nil || owner == central.identifier || finished else { return }
        reset()
        owner = central.identifier
        state = "Sender connected."
    }

    func peripheralManager(_ peripheral: CBPeripheralManager, central: CBCentral,
                           didUnsubscribeFrom characteristic: CBCharacteristic) {
        guard owner == central.identifier else { return }
        if !finished && !buffer.isEmpty { state = "Sender disconnected before finishing." }
        reset()
    }

    private func reset() {
        owner = nil
        buffer = Data()
        finished = false
        pendingStatus = nil
        progress = 0
    }

    // MARK: - Receiving

    func peripheralManager(_ peripheral: CBPeripheralManager,
                           didReceiveWrite requests: [CBATTRequest]) {
        guard let first = requests.first else { return }

        // Reject the whole batch if any part of it is not acceptable.
        let acceptable = !finished && requests.allSatisfy {
            $0.central.identifier == owner && $0.characteristic.uuid == Self.dataUUID
        }
        guard acceptable else {
            peripheral.respond(to: first, withResult: .writeNotPermitted)
            return
        }

        for request in requests {
            buffer.append(request.value ?? Data())
        }
        // CoreBluetooth wants exactly one response per batch.
        peripheral.respond(to: first, withResult: .success)
        process()
    }

    private func process() {
        guard !finished, buffer.count >= Self.headerSize else { return }
        let header = [UInt8](buffer.prefix(Self.headerSize))
        func number(_ range: Range<Int>) -> Int {
            header[range].reduce(0) { ($0 << 8) | Int($1) }
        }

        let nameLength = number(4..<6)
        let fileSize = number(6..<10)
        guard Array(header[0..<4]) == Array("BTS1".utf8),
              nameLength > 0, nameLength <= Self.maxNameBytes else {
            return finish(.badHeader)
        }
        guard fileSize <= Self.maxFileBytes else { return finish(.tooLarge) }

        let contentStart = Self.headerSize + nameLength
        let total = contentStart + fileSize
        guard buffer.count <= total else { return finish(.badHeader) }
        progress = Double(buffer.count) / Double(total)
        state = "Receiving... \(Int(progress * 100))%"
        guard buffer.count == total else { return }

        let bytes = Data(buffer)  // re-base indices at zero
        let content = bytes.subdata(in: contentStart..<total)
        guard Array(SHA256.hash(data: content)) == Array(header[10..<42]) else {
            return finish(.badHash)
        }
        let rawName = String(decoding: bytes.subdata(in: Self.headerSize..<contentStart),
                             as: UTF8.self)
        do {
            let url = try Self.save(content, named: rawName)
            files = Self.savedFiles()
            finish(.done, received: content.count, message: "Saved \(url.lastPathComponent)")
        } catch {
            finish(.saveFailed)
        }
    }

    private func finish(_ code: Code, received: Int = 0, message: String? = nil) {
        finished = true
        buffer = Data()
        state = message ?? "Transfer failed (code \(code.rawValue)). Send again."
        var reply = Data([code.rawValue])
        for shift in [24, 16, 8, 0] {
            reply.append(UInt8((received >> shift) & 0xFF))
        }
        pendingStatus = reply
        flushStatus()
    }

    private func flushStatus() {
        guard let reply = pendingStatus else { return }
        if manager.updateValue(reply, for: statusCharacteristic, onSubscribedCentrals: nil) {
            pendingStatus = nil
        }
    }

    func peripheralManagerIsReady(toUpdateSubscribers peripheral: CBPeripheralManager) {
        flushStatus()
    }

    // MARK: - Files

    private static var folder: URL {
        FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("BTSend", isDirectory: true)
    }

    static func savedFiles() -> [URL] {
        let found = (try? FileManager.default.contentsOfDirectory(
            at: folder, includingPropertiesForKeys: nil)) ?? []
        return found.sorted { $0.lastPathComponent < $1.lastPathComponent }
    }

    /// The name comes from the network, so never trust it as a path.
    private static func safeName(_ raw: String) -> String {
        let leaf = raw.split(whereSeparator: { $0 == "/" || $0 == "\\" }).last.map(String.init) ?? ""
        let cleaned = String(String.UnicodeScalarView(
            leaf.unicodeScalars.filter { !CharacterSet.controlCharacters.contains($0) }))
        let trimmed = String(cleaned.drop(while: { $0 == "." }))
        return trimmed.isEmpty ? "received-file" : trimmed
    }

    private static func save(_ content: Data, named raw: String) throws -> URL {
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        let name = safeName(raw) as NSString
        let stem = name.deletingPathExtension
        let ext = name.pathExtension
        var url = folder.appendingPathComponent(name as String)
        var copy = 1
        while FileManager.default.fileExists(atPath: url.path) {  // never overwrite
            let candidate = ext.isEmpty ? "\(stem)-\(copy)" : "\(stem)-\(copy).\(ext)"
            url = folder.appendingPathComponent(candidate)
            copy += 1
        }
        try content.write(to: url, options: .atomic)
        return url
    }
}
