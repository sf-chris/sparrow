import AVFoundation
import SwiftUI

/// The first screen: find this household's Sparrow. Scanning the code from
/// You → Add a phone opens it signed in; typing the address opens its sign-in.
struct SetupView: View {
  @ObservedObject var model: AppModel
  @State private var scanning = false
  @State private var typed = ""
  @State private var problem: String?
  @FocusState private var typing: Bool

  private let teal = Color(red: 0x15 / 255, green: 0x60 / 255, blue: 0x68 / 255)
  private let paper = Color(red: 0xEA / 255, green: 0xE9 / 255, blue: 0xE5 / 255)

  var body: some View {
    ScrollView {
      VStack(alignment: .leading, spacing: 28) {
        VStack(alignment: .leading, spacing: 14) {
          Image("Mark")
            .resizable()
            .frame(width: 64, height: 64)
            .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
            .accessibilityHidden(true)
          Text("Open your Sparrow")
            .font(.system(size: 34, weight: .heavy))
          Text("On your computer, open Sparrow, then You › Add a phone, and scan the code.")
            .font(.body)
            .foregroundStyle(.secondary)
        }

        Button {
          problem = nil
          scanning = true
        } label: {
          Label("Scan the code", systemImage: "qrcode.viewfinder")
            .font(.headline)
            .frame(maxWidth: .infinity, minHeight: 52)
        }
        .buttonStyle(.borderedProminent)
        .tint(teal)
        .clipShape(Capsule())

        VStack(alignment: .leading, spacing: 10) {
          Text("Or type its address")
            .font(.subheadline.weight(.semibold))
          TextField("sparrow.example.com", text: $typed)
            .keyboardType(.URL)
            .textContentType(.URL)
            .textInputAutocapitalization(.never)
            .autocorrectionDisabled()
            .submitLabel(.go)
            .focused($typing)
            .onSubmit(openTyped)
            .padding(.horizontal, 14)
            .frame(minHeight: 48)
            .background(Color(.systemBackground), in: RoundedRectangle(cornerRadius: 12))
            .overlay(RoundedRectangle(cornerRadius: 12).stroke(Color.primary.opacity(0.15)))
          Button("Open", action: openTyped)
            .font(.headline)
            .frame(maxWidth: .infinity, minHeight: 48)
            .buttonStyle(.bordered)
            .tint(teal)
            .clipShape(Capsule())
            .disabled(typed.trimmingCharacters(in: .whitespaces).isEmpty)
        }

        if let problem {
          Text(problem)
            .font(.callout)
            .foregroundStyle(.red)
            .accessibilityAddTraits(.isStaticText)
        }
      }
      .padding(24)
      .padding(.top, 32)
      .frame(maxWidth: 520, alignment: .leading)
      .frame(maxWidth: .infinity)
    }
    .background(paper.ignoresSafeArea())
    .preferredColorScheme(.light)
    .sheet(isPresented: $scanning) {
      ScannerSheet { text in
        scanning = false
        guard let page = URL(string: text), AppModel.origin(of: page) != nil else {
          problem = "That code isn’t a Sparrow address. Scan the one from Add a phone."
          return
        }
        model.open(page)
      }
    }
  }

  private func openTyped() {
    guard let address = AppModel.address(from: typed) else {
      problem = "Type the address you open Sparrow at, like sparrow.example.com."
      return
    }
    typing = false
    model.open(address)
  }
}

/// The camera, looking for a QR code.
private struct ScannerSheet: View {
  let found: (String) -> Void
  @Environment(\.dismiss) private var dismiss
  @State private var allowed = AVCaptureDevice.authorizationStatus(for: .video) != .denied

  var body: some View {
    NavigationStack {
      Group {
        if allowed {
          ScannerView(found: found, refused: { allowed = false })
            .ignoresSafeArea(edges: .bottom)
        } else {
          VStack(spacing: 16) {
            Image(systemName: "camera.fill").font(.largeTitle).foregroundStyle(.secondary)
            Text("Sparrow needs the camera to scan the code.")
              .multilineTextAlignment(.center)
            Button("Open Settings") {
              if let url = URL(string: UIApplication.openSettingsURLString) {
                UIApplication.shared.open(url)
              }
            }
            .buttonStyle(.borderedProminent)
          }
          .padding(32)
        }
      }
      .navigationTitle("Scan the code")
      .navigationBarTitleDisplayMode(.inline)
      .toolbar {
        ToolbarItem(placement: .cancellationAction) {
          Button("Cancel") { dismiss() }
        }
      }
    }
  }
}

private struct ScannerView: UIViewControllerRepresentable {
  let found: (String) -> Void
  let refused: () -> Void

  func makeUIViewController(context: Context) -> ScannerController {
    let controller = ScannerController()
    controller.found = found
    controller.refused = refused
    return controller
  }

  func updateUIViewController(_ controller: ScannerController, context: Context) {}
}

final class ScannerController: UIViewController, AVCaptureMetadataOutputObjectsDelegate {
  var found: ((String) -> Void)?
  var refused: (() -> Void)?
  private let session = AVCaptureSession()
  private var preview: AVCaptureVideoPreviewLayer?
  private var done = false

  override func viewDidLoad() {
    super.viewDidLoad()
    view.backgroundColor = .black
    AVCaptureDevice.requestAccess(for: .video) { granted in
      DispatchQueue.main.async {
        if granted { self.setUp() } else { self.refused?() }
      }
    }
  }

  private func setUp() {
    guard let camera = AVCaptureDevice.default(for: .video),
      let input = try? AVCaptureDeviceInput(device: camera), session.canAddInput(input)
    else { return }
    session.addInput(input)
    let output = AVCaptureMetadataOutput()
    guard session.canAddOutput(output) else { return }
    session.addOutput(output)
    output.setMetadataObjectsDelegate(self, queue: .main)
    output.metadataObjectTypes = [.qr]
    let layer = AVCaptureVideoPreviewLayer(session: session)
    layer.videoGravity = .resizeAspectFill
    layer.frame = view.bounds
    view.layer.addSublayer(layer)
    preview = layer
    DispatchQueue.global(qos: .userInitiated).async { self.session.startRunning() }
  }

  override func viewDidLayoutSubviews() {
    super.viewDidLayoutSubviews()
    preview?.frame = view.bounds
  }

  override func viewWillDisappear(_ animated: Bool) {
    super.viewWillDisappear(animated)
    if session.isRunning {
      DispatchQueue.global(qos: .userInitiated).async { self.session.stopRunning() }
    }
  }

  func metadataOutput(
    _ output: AVCaptureMetadataOutput, didOutput objects: [AVMetadataObject],
    from connection: AVCaptureConnection
  ) {
    guard !done,
      let text = objects.compactMap({ ($0 as? AVMetadataMachineReadableCodeObject)?.stringValue })
        .first
    else { return }
    done = true
    UINotificationFeedbackGenerator().notificationOccurred(.success)
    found?(text)
  }
}
