import AppKit
import PDFKit
import Vision

enum ScanError: Error {
    case unreadableDocument, missingPage(Int), unreadablePage(Int), missingSecurity(Int)
}

guard CommandLine.arguments.count == 2,
      let pdf = PDFDocument(url: URL(fileURLWithPath: CommandLine.arguments[1])) else {
    throw ScanError.unreadableDocument
}
let allowedFields = Set([
    "WK KELLOGG COMPANY COM", "10/02/2023 Transfer In", "19.000", "$0.00",
    "10/16/2023 Sale", "$5.04", "Cash in lieu $10.08000 per share x", ".500 shares",
])

for pageNumber in [26, 37] {
    guard let page = pdf.page(at: pageNumber - 1) else { throw ScanError.missingPage(pageNumber) }
    let thumbnail = page.thumbnail(of: NSSize(width: 2600, height: 3400), for: .mediaBox)
    guard let image = thumbnail.cgImage(forProposedRect: nil, context: nil, hints: nil) else {
        throw ScanError.unreadablePage(pageNumber)
    }
    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    request.usesLanguageCorrection = false
    try VNImageRequestHandler(cgImage: image).perform([request])
    let fields = (request.results ?? []).compactMap { observation in
        observation.topCandidates(1).first.map { (text: $0.string, rect: observation.boundingBox) }
    }
    guard let row = fields.first(where: { $0.text == "WK KELLOGG COMPANY COM" }) else {
        throw ScanError.missingSecurity(pageNumber)
    }
    for field in fields {
        let sameRow = abs(field.rect.midY - row.rect.midY) < 0.006
        let descriptionLine = pageNumber == 37 && (0.63..<0.72).contains(field.rect.midY)
            && (field.text.hasPrefix("Cash in lieu ") || field.text.hasSuffix(" shares"))
        if (sameRow || descriptionLine) && allowedFields.contains(field.text) {
            print("\(pageNumber)\t\(field.text)")
        }
        if pageNumber == 37 && field.text == "Page 33 of 44" {
            print("\(pageNumber)\t\(field.text)")
        }
    }
}
