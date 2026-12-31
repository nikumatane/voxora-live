// swiftc -parse-as-library -DVOXORA_TIMING_TESTS CaptionAppearance.swift SubtitlePanel.swift VoxoraMac.swift tests/CaptureTimingTests.swift -o /tmp/timing-tests
import CoreMedia
import Foundation

@main
struct CaptureTimingTests {
    static func main() throws {
        func ms(_ value: Int64) -> CMTime { CMTime(value: value, timescale: 1000) }
        // end_ns and the overlay clock must be comparable, including after sleep.
        let before = Int64(DispatchTime.now().uptimeNanoseconds)
        let host = CMClockGetTime(CMClockGetHostTimeClock()).convertScale(1_000_000_000, method: .default)
        let after = Int64(DispatchTime.now().uptimeNanoseconds)
        precondition((before - 1 ... after + 1).contains(host.value))

        var timing = CaptureTiming()
        let first = timing.record(pts: ms(1000), callback: ms(1015), samples: 160, pcmNS: 500_000)!
        precondition(first["capture_ms"] as? Double == 5)
        precondition(first["end_ns"] as? Int64 == 1_010_000_000)
        precondition(first["end_ms"] as? Int == 10)

        // One comparable buffer and one with a PTS in the future.
        let pending = timing.record(pts: ms(1010), callback: ms(1518), samples: 8000, pcmNS: 100_000)
        precondition(pending == nil)
        let next = timing.record(pts: ms(1510), callback: ms(2009), samples: 8000, pcmNS: 300_000)!
        precondition(next["capture_ms"] as? Double == 8)
        precondition(next["pcm_ms"] as? Double == 0.2)
        precondition(next["samples"] as? Int == 2 && next["valid_samples"] as? Int == 1)
        precondition(next["end_ms"] as? Int == 1010)
        let json = try JSONSerialization.data(withJSONObject: next)
        let event = try JSONSerialization.jsonObject(with: json) as! [String: Any]
        precondition(event["end_ns"] is NSNull)

        for pts in [CMTime.invalid, .indefinite, ms(-100), ms(1), ms(20_000)] {
            let row = timing.record(pts: pts, callback: ms(20_000), samples: 16_000, pcmNS: 0)!
            precondition(row["capture_ms"] is NSNull && row["valid_samples"] as? Int == 0)
            precondition(JSONSerialization.isValidJSONObject(row))
        }
        print("Capture timing tests passed")
    }
}
