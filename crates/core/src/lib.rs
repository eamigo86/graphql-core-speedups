//! Pure-Rust core of graphql-core-speedups: logic that needs no Python.

/// Smallest value of the GraphQL `Int` scalar, `-(2^31)`.
pub const GRAPHQL_INT_MIN: i64 = -(1 << 31);

/// Largest value of the GraphQL `Int` scalar, `2^31 - 1`.
pub const GRAPHQL_INT_MAX: i64 = (1 << 31) - 1;

/// Tell whether `n` is representable as a GraphQL `Int` (a signed 32-bit integer).
#[must_use]
pub fn is_graphql_int(n: i64) -> bool {
    (GRAPHQL_INT_MIN..=GRAPHQL_INT_MAX).contains(&n)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn int_range_is_signed_32_bit() {
        assert!(is_graphql_int(0));
        assert!(is_graphql_int(i64::from(i32::MIN)));
        assert!(is_graphql_int(i64::from(i32::MAX)));
        assert!(!is_graphql_int(i64::from(i32::MIN) - 1));
        assert!(!is_graphql_int(i64::from(i32::MAX) + 1));
    }
}
