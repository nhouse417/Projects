// Tests for shrink_box, depths_in_box and robust_depth (box_depth.hpp).
// Written before the implementation, so they start red.

#include <cmath>
#include <optional>
#include <vector>

#include <gtest/gtest.h>

#include "fusion_cpp/box_depth.hpp"

namespace fusion_cpp {
namespace {

constexpr float kTolerance = 1e-4f;

void expect_box_near(const Box2D& actual, const Box2D& expected) {
  EXPECT_NEAR(actual.x1, expected.x1, kTolerance);
  EXPECT_NEAR(actual.y1, expected.y1, kTolerance);
  EXPECT_NEAR(actual.x2, expected.x2, kTolerance);
  EXPECT_NEAR(actual.y2, expected.y2, kTolerance);
}

// A projected point at pixel (u, v) with the given depth. The index isn't
// used by these functions.
ProjectedPoint at(float u, float v, float depth) { return {u, v, depth, 0}; }

// The depth, or NaN when there's none, so a missing value fails
// EXPECT_FLOAT_EQ instead of dereferencing an empty optional.
float depth_or_nan(const std::optional<float>& depth) { return depth.value_or(std::nanf("")); }

// shrink_box

// 200 x 200 centered at (200, 150); 80% of it is 160 x 160 around the same center.
TEST(ShrinkBox, KeepsCenterAndScalesSize) {
  expect_box_near(shrink_box({100, 50, 300, 250}, 0.8f), {120, 70, 280, 230});
}

// Width and height differ and the box is away from the origin, so scaling
// the corners themselves (x1 * factor) or only one axis shows up. 100 x 40
// centered at (60, 40); half of it is 50 x 20.
TEST(ShrinkBox, NonSquareBoxOffOrigin) {
  expect_box_near(shrink_box({10, 20, 110, 60}, 0.5f), {35, 30, 85, 50});
}

TEST(ShrinkBox, FactorOneLeavesBoxUnchanged) {
  expect_box_near(shrink_box({12.5f, 7, 40, 90}, 1.f), {12.5f, 7, 40, 90});
}

// depths_in_box

const Box2D kBox{100, 50, 200, 150};

TEST(DepthsInBox, KeepsOnlyPointsInside) {
  const std::vector<float> out = depths_in_box(
      {
          at(150, 100, 10),  // inside
          at(90, 100, 11),   // left
          at(210, 100, 12),  // right
          at(150, 40, 13),   // above
          at(150, 160, 14),  // below
          at(120, 60, 15),   // inside
      },
      kBox);
  EXPECT_EQ(out, (std::vector<float>{10, 15}));
}

// Half-open, like the image bounds in project_points: x1 and y1 are inside,
// x2 and y2 are not.
TEST(DepthsInBox, BoxEdges) {
  const std::vector<float> out = depths_in_box(
      {
          at(100, 100, 1),  // u = x1, kept
          at(200, 100, 2),  // u = x2, dropped
          at(150, 50, 3),   // v = y1, kept
          at(150, 150, 4),  // v = y2, dropped
      },
      kBox);
  EXPECT_EQ(out, (std::vector<float>{1, 3}));
}

// The depths come out in the points' order, not sorted.
TEST(DepthsInBox, KeepsInputOrder) {
  EXPECT_EQ(depths_in_box({at(150, 100, 30), at(160, 110, 10), at(170, 120, 20)}, kBox),
            (std::vector<float>{30, 10, 20}));
}

TEST(DepthsInBox, EmptyInputGivesEmptyOutput) { EXPECT_TRUE(depths_in_box({}, kBox).empty()); }

// robust_depth

// Unsorted input: the median is the middle value after sorting (12), not the
// middle element as given (14).
TEST(RobustDepth, MedianOfUnsortedInput) {
  EXPECT_FLOAT_EQ(depth_or_nan(robust_depth({12, 10, 14, 11, 13}, 0.5f, 1)), 12.f);
}

// Why a percentile and not the mean: 8 points on a car at about 10 m, plus 3
// background points at about 30 m seen past its edge. The median stays on the
// car (10.1 m); the mean would be 15.4 m.
TEST(RobustDepth, MedianIgnoresBackgroundBleed) {
  const std::vector<float> depths{9.8f, 30, 10.3f, 9.6f, 31, 10.0f, 9.9f, 29, 10.2f, 9.7f, 10.1f};
  EXPECT_FLOAT_EQ(depth_or_nan(robust_depth(depths, 0.5f, 1)), 10.1f);
}

// 0 is the nearest depth, 1 the farthest, and 0.25 of 5 values is element
// round(0.25 * 4) = 1.
TEST(RobustDepth, PercentileEnds) {
  const std::vector<float> depths{5, 6, 7, 8, 9};
  EXPECT_FLOAT_EQ(depth_or_nan(robust_depth(depths, 0.f, 1)), 5.f);
  EXPECT_FLOAT_EQ(depth_or_nan(robust_depth(depths, 0.25f, 1)), 6.f);
  EXPECT_FLOAT_EQ(depth_or_nan(robust_depth(depths, 1.f, 1)), 9.f);
}

// Nearest rank rounds the index. With 6 values, 0.35 * 5 = 1.75 gives element
// 2 and 0.25 * 5 = 1.25 gives element 1. Truncating would give 1 for both,
// rounding up 2 for both, and using n instead of n - 1 (0.25 * 6 = 1.5)
// would give 2.
TEST(RobustDepth, IndexIsRounded) {
  const std::vector<float> depths{1, 2, 3, 4, 5, 6};
  EXPECT_FLOAT_EQ(depth_or_nan(robust_depth(depths, 0.35f, 1)), 3.f);
  EXPECT_FLOAT_EQ(depth_or_nan(robust_depth(depths, 0.25f, 1)), 2.f);
}

// Fewer than min_points gives no depth; exactly min_points gives one.
TEST(RobustDepth, MinPoints) {
  EXPECT_FALSE(robust_depth({10, 11, 12, 13}, 0.5f, 5).has_value());
  EXPECT_FLOAT_EQ(depth_or_nan(robust_depth({10, 11, 12, 13, 14}, 0.5f, 5)), 12.f);
}

// An empty box has no depth even with min_points 0: there's nothing to take
// a percentile of (and n - 1 would wrap around).
TEST(RobustDepth, EmptyHasNoDepth) {
  EXPECT_FALSE(robust_depth({}, 0.5f, 1).has_value());
  EXPECT_FALSE(robust_depth({}, 0.5f, 0).has_value());
}

}  // namespace
}  // namespace fusion_cpp
