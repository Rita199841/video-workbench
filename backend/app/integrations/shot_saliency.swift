import Foundation
import Vision

// Vision boxes are normalized with the origin at bottom left. Convert to FFmpeg coordinates.
for file in CommandLine.arguments.dropFirst() {
    let request = VNGenerateAttentionBasedSaliencyImageRequest()
    let image = VNImageRequestHandler(url: URL(fileURLWithPath: file), options: [:])
    do {
        try image.perform([request])
    } catch {
        continue
    }
    if let box = request.results?.first?.salientObjects?.first?.boundingBox {
        print(box.midX, 1 - box.midY)
    }
}
