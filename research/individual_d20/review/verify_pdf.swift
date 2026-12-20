// Independent PDF coordinate check supplied by /root/d20_independent_review
import Foundation
import PDFKit
let root = URL(fileURLWithPath: CommandLine.arguments[1])
let cases = [("hamb_payx",70,"US7043261079","31.01.20"),("duess_fe",177,"US3379321074","06.02.20"),("duess_rsg_mar",440,"US7607591002","31.03.20"),("hamburg_2020-04-02",54,"US1101221083","02.04.20"),("duess_2020-04-06",387,"US2566771059","06.04.20"),("duess_2020-04-08",391,"US3703341046","08.04.20"),("duess_2020-04-09",400,"US4404521001","09.04.20"),("hamb_pfe",73,"US7170811035","07.05.20"),("hamburg_2020-05-29",58,"US2786421030","29.05.20"),("hamburg_2020-05-29",59,"US3021301094","29.05.20"),("hamburg_2020-07-02",50,"US1101221083","02.07.20"),("duess_2020-07-06",484,"US2566771059","06.07.20"),("duess_2020-07-09",495,"US3703341046","09.07.20"),("duess_2020-07-10",509,"US4404521001","10.07.20"),("duess_cag",360,"US2058871029","03.08.20"),("duess_wec",471,"US92939U1060","13.08.20"),("duess_2020-09-16",371,"US30040W1080","16.09.20"),("hamb_att",47,"US00206R1023","08.10.20"),("duess_2020-10-16",383,"US4404521001","16.10.20"),("hamburg_2020-10-22",54,"US1941621039","22.10.20"),("hamburg_2020-10-29",52,"US22160K1051","29.10.20"),("hamb_mcd",66,"US5801351017","30.11.20"),("duess_2020-12-03",418,"US25746U1097","03.12.20"),("duess_aee",302,"US0236081024","08.12.20"),("hamb_gild",56,"US3755581036","14.12.20"),("duess_rsg_dec",340,"US7607591002","31.12.20")]
for (source, number, isin, date) in cases {
  let doc = PDFDocument(url:root.appendingPathComponent(source))!
  let page = doc.page(at:number-1)!
  let text = page.string!
  let ns = text as NSString
  func box(_ range:NSRange) -> CGRect { page.selection(for:range)!.bounds(for:page) }
  let heading = box(ns.range(of:"Ex-\nDividende\nam"))
  let security = box(ns.range(of:isin))
  let regex = try NSRegularExpression(pattern:"\\b"+NSRegularExpression.escapedPattern(for:date)+"\\b")
  let matched = regex.matches(in:text,range:NSRange(location:0,length:ns.length)).map { box($0.range) }.filter { abs($0.midX-security.midX)<3 && abs($0.midY-heading.midY)<3 }
  precondition(matched.count==1, "\(source) p\(number) \(isin) \(date)")
  print("PASS", source, number, isin, date)
}
