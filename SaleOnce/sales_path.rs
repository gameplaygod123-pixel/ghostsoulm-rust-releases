#![cfg_attr(not(test), no_std)]
core::arch::global_asm!(include_str!("sales_path.s"), options(raw));

#[cfg(test)]
mod tests {
    extern "win64" {
        fn check_level60_test(frame: *const i32, misses: i32) -> u64;
    }

    fn step(frame: [i32; 4], misses: &mut i32) -> u32 {
        let result = unsafe { check_level60_test(frame.as_ptr(), *misses) };
        let status = result as u32;
        *misses = (result >> 32) as i32;
        if status == 0 { *misses += 1; }
        status
    }

    #[test]
    fn wait_for_scroll_and_use_fresh_position() {
        let mut n = 0;
        for y in [678, 640, 605] {
            assert_eq!(step([3, y+3, 1760, y], &mut n), 0);
        }
        assert_eq!(step([3, 609, 1760, 606], &mut n), 3);
        assert_eq!(n, 0);
    }

    #[test]
    fn interrupted_candidate_and_clear() {
        let mut n = 0;
        let row = [3, 609, 1760, 606];
        for state in [0, 1, 2, 4] {
            assert_eq!(step(row, &mut n), 0);
            assert_eq!(step([state, 0, 0, 0], &mut n), state as u32);
            assert!(n >= 0);
        }
    }

    #[test]
    fn reject_wrong_button_or_neighbor_and_bound_retries() {
        for row in [[3,609,1760,435],[3,609,1650,606],[3,609,1760,678]] {
            let mut n = 0;
            for i in 1..=12 {
                assert_eq!(step(row,&mut n),0);
                assert_eq!(n,i);
            }
        }
    }

    #[test]
    fn two_devices_have_independent_state() {
        let (mut a,mut b)=(0,0);
        let one=[3,609,1760,606];
        let two=[3,825,1760,825];
        assert_eq!(step(one,&mut a),0);
        assert_eq!(step(two,&mut b),0);
        assert_eq!(step(one,&mut a),3);
        assert_eq!(step(two,&mut b),3);
    }
}

