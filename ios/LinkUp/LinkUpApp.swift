import SwiftUI

@main
struct LinkUpApp: App {
    var body: some Scene {
        WindowGroup {
            WebView()
                .background(Color(red: 247 / 255, green: 248 / 255, blue: 246 / 255))
                .ignoresSafeArea()
                .preferredColorScheme(.light)
        }
    }
}
