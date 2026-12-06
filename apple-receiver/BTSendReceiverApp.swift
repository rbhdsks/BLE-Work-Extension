//  BTSendReceiverApp.swift
//  A one screen SwiftUI app for iPhone, iPad and Mac.

import SwiftUI
#if os(iOS)
import UIKit
#endif

@main
struct BTSendReceiverApp: App {
    var body: some Scene {
        WindowGroup { ReceiverView() }
    }
}

struct ReceiverView: View {
    @StateObject private var receiver = Receiver()

    var body: some View {
        VStack(alignment: .leading, spacing: 20) {
            Text("BTSend").font(.largeTitle.bold())
            Text(receiver.state).foregroundColor(.secondary)
            if receiver.progress > 0 {
                ProgressView(value: min(receiver.progress, 1))
            }
            Text("Received files").font(.headline)
            if receiver.files.isEmpty {
                Text("Nothing yet.").foregroundColor(.secondary)
                Spacer()
            } else {
                List(receiver.files, id: \.self) { url in
                    FileRow(url: url)
                }
                .listStyle(.plain)
            }
        }
        .padding(24)
        .frame(minWidth: 320, minHeight: 420)
        .onAppear { keepAwake(true) }
        .onDisappear { keepAwake(false) }
    }

    // iOS stops normal advertising in the background, so keep the screen on.
    private func keepAwake(_ on: Bool) {
        #if os(iOS)
        UIApplication.shared.isIdleTimerDisabled = on
        #endif
    }
}

/// File name, a text preview for .txt files, and a share button.
struct FileRow: View {
    let url: URL

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Text(url.lastPathComponent)
                Spacer()
                ShareLink(item: url) { Image(systemName: "square.and.arrow.up") }
            }
            if url.pathExtension.lowercased() == "txt",
               let text = try? String(contentsOf: url, encoding: .utf8) {
                Text(String(text.prefix(300)))
                    .font(.caption.monospaced())
                    .foregroundColor(.secondary)
            }
        }
        .padding(.vertical, 4)
    }
}
