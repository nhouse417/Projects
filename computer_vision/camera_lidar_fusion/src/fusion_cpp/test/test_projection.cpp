// Tests for project_points (projection.hpp). Written before the
// implementation, so they start red.

#include <vector>

#include <gtest/gtest.h>
#include <Eigen/Core>
#include <Eigen/Geometry>

#include "fusion_cpp/projection.hpp"

namespace fusion_cpp {
namespace {

constexpr float kPixelTolerance = 1e-3f;

// fx != fy and cx != cy, so swapping either pair moves the point. With these
// numbers the edge cases below come out exact in floating point.
constexpr int kW = 640;
constexpr int kH = 480;

Eigen::Matrix3d simple_k() {
  Eigen::Matrix3d K;
  K << 640, 0, 320,  //
      0, 480, 240,   //
      0, 0, 1;
  return K;
}

// The simple tests give points already in the camera frame (x right, y down,
// z forward) and use an identity transform.
std::vector<ProjectedPoint> project_camera_points(const std::vector<Eigen::Vector3f>& points) {
  return project_points(points, Eigen::Isometry3d::Identity(), simple_k(), kW, kH);
}

TEST(ProjectPoints, OnAxisLandsOnPrincipalPoint) {
  const std::vector<ProjectedPoint> out = project_camera_points({{0, 0, 10}});
  ASSERT_EQ(out.size(), 1u);
  EXPECT_NEAR(out[0].u, 320.f, kPixelTolerance);
  EXPECT_NEAR(out[0].v, 240.f, kPixelTolerance);
  EXPECT_FLOAT_EQ(out[0].depth, 10.f);
  EXPECT_EQ(out[0].index, 0);
}

// u = fx * x / z + cx = 640 * 2 / 8 + 320 = 480
// v = fy * y / z + cy = 480 * -1 / 8 + 240 = 180
TEST(ProjectPoints, KnownPoint) {
  const std::vector<ProjectedPoint> out = project_camera_points({{2, -1, 8}});
  ASSERT_EQ(out.size(), 1u);
  EXPECT_NEAR(out[0].u, 480.f, kPixelTolerance);
  EXPECT_NEAR(out[0].v, 180.f, kPixelTolerance);
}

// The point is 13 m away (3-4-12 triangle) but 12 m ahead of the camera. A3
// back-projects a box center along its ray, which needs z, not the range.
TEST(ProjectPoints, DepthIsCameraZNotRange) {
  const std::vector<ProjectedPoint> out = project_camera_points({{3, 4, 12}});
  ASSERT_EQ(out.size(), 1u);
  EXPECT_FLOAT_EQ(out[0].depth, 12.f);
  EXPECT_NEAR(out[0].u, 480.f, kPixelTolerance);
  EXPECT_NEAR(out[0].v, 400.f, kPixelTolerance);
}

// (1, 1, -10) is behind the camera, but dividing by its negative z puts it at
// (256, 192), inside the image. Only the z check removes it. z = 0 would
// divide by zero.
TEST(ProjectPoints, BehindCameraIsDropped) {
  EXPECT_TRUE(project_camera_points({{1, 1, -10}, {0, 0, 0}}).empty());
}

// Off each side of the image, then one point inside so an empty result can't pass.
TEST(ProjectPoints, OutsideImageIsDropped) {
  const std::vector<ProjectedPoint> out = project_camera_points({
      {-2, 0, 2},  // u = -320, left
      {2, 0, 2},   // u = 960, right
      {0, -2, 2},  // v = -240, above
      {0, 2, 2},   // v = 720, below
      {0, 0, 5},   // inside
  });
  ASSERT_EQ(out.size(), 1u);
  EXPECT_EQ(out[0].index, 4);
}

// The image covers 0 <= u < W and 0 <= v < H, as in the KITTI devkit: pixel
// column floor(u), so u = W would be one column past the last.
TEST(ProjectPoints, ImageEdges) {
  const std::vector<ProjectedPoint> out = project_camera_points({
      {-1, 0, 2},  // u = 0, kept
      {1, 0, 2},   // u = 640 = W, dropped
      {0, -1, 2},  // v = 0, kept
      {0, 1, 2},   // v = 480 = H, dropped
  });
  ASSERT_EQ(out.size(), 2u);
  EXPECT_EQ(out[0].index, 0);
  EXPECT_NEAR(out[0].u, 0.f, kPixelTolerance);
  EXPECT_EQ(out[1].index, 2);
  EXPECT_NEAR(out[1].v, 0.f, kPixelTolerance);
}

// index is the position in the input, not in the output.
TEST(ProjectPoints, KeepsInputIndexAndOrder) {
  const std::vector<ProjectedPoint> out = project_camera_points({
      {0, 0, 10},    // kept
      {0, 0, -1},    // behind
      {1, 1, 10},    // kept: u = 384, v = 288
      {10, 0, 1},    // outside
      {-1, -1, 10},  // kept
  });
  ASSERT_EQ(out.size(), 3u);
  EXPECT_EQ(out[0].index, 0);
  EXPECT_EQ(out[1].index, 2);
  EXPECT_EQ(out[2].index, 4);
  EXPECT_NEAR(out[1].u, 384.f, kPixelTolerance);
  EXPECT_NEAR(out[1].v, 288.f, kPixelTolerance);
}

// A LiDAR-to-camera transform shaped like KITTI's: the LiDAR has x forward,
// y left, z up; the camera has x right, y down, z forward. The point lands at
// camera (-0.5, 0.5, 12). Applying the inverse instead puts it behind the
// camera, so it would be dropped.
TEST(ProjectPoints, AppliesTransformNotItsInverse) {
  Eigen::Isometry3d T_cam_velo = Eigen::Isometry3d::Identity();
  T_cam_velo.linear() << 0, -1, 0,  //
      0, 0, -1,                     //
      1, 0, 0;
  T_cam_velo.translation() << 0.5, 0, 2;

  const std::vector<ProjectedPoint> out =
      project_points({{10, 1, -0.5f}}, T_cam_velo, simple_k(), kW, kH);
  ASSERT_EQ(out.size(), 1u);
  EXPECT_NEAR(out[0].u, 640.0 * -0.5 / 12 + 320, kPixelTolerance);
  EXPECT_NEAR(out[0].v, 480.0 * 0.5 / 12 + 240, kPixelTolerance);
  EXPECT_FLOAT_EQ(out[0].depth, 12.f);
}

TEST(ProjectPoints, EmptyInputGivesEmptyOutput) { EXPECT_TRUE(project_camera_points({}).empty()); }

// The node uses the TF tree (velodyne -> camera_rect -> camera_02) and
// camera_info's K, not KITTI's P2. With real KITTI calibration (the same
// values as tests/test_kitti_to_bag.py), that has to land on the same pixel
// as KITTI's own chain, x = P2 * R0_rect * Tr_velo_cam * X. Using P2 after
// the TF instead of K would count P2's ~6 cm baseline twice.
TEST(ProjectPoints, KittiCalibrationMatchesP2Chain) {
  Eigen::Matrix<double, 3, 4> P2;
  P2 << 7.215377e+02, 0.000000e+00, 6.095593e+02, 4.485728e+01,  //
      0.000000e+00, 7.215377e+02, 1.728540e+02, 2.163791e-01,    //
      0.000000e+00, 0.000000e+00, 1.000000e+00, 2.745884e-03;
  Eigen::Matrix3d R0_rect;
  R0_rect << 9.999239e-01, 9.837760e-03, -7.445048e-03,  //
      -9.869795e-03, 9.999421e-01, -4.278459e-03,        //
      7.402527e-03, 4.351614e-03, 9.999631e-01;
  Eigen::Matrix<double, 3, 4> Tr_velo_cam;
  Tr_velo_cam << 7.533745e-03, -9.999714e-01, -6.166020e-04, -4.069766e-03,  //
      1.480249e-02, 7.280733e-04, -9.998902e-01, -7.631618e-02,              //
      9.998621e-01, 7.523790e-03, 1.480755e-02, -2.717806e-01;
  constexpr int kKittiW = 1242;
  constexpr int kKittiH = 375;

  // What the TF tree holds: velodyne -> camera_rect is R0_rect * Tr_velo_cam,
  // and camera_rect -> camera_02 is the shift t = K^-1 * P2[:, 3].
  const Eigen::Matrix3d K = P2.leftCols<3>();
  Eigen::Isometry3d T_rect_velo = Eigen::Isometry3d::Identity();
  T_rect_velo.linear() = R0_rect * Tr_velo_cam.leftCols<3>();
  T_rect_velo.translation() = R0_rect * Tr_velo_cam.col(3);
  Eigen::Isometry3d T_cam_rect = Eigen::Isometry3d::Identity();
  T_cam_rect.translation() = K.inverse() * P2.col(3);
  const Eigen::Isometry3d T_cam_velo = T_cam_rect * T_rect_velo;

  // Ahead of the car at 6-40 m, then one behind it and one far to the side.
  const std::vector<Eigen::Vector3f> points{{10, 2, -1}, {25, -5, 0.5f}, {6, 0.5f, -1.2f},
                                            {40, 8, 1},  {-10, 0, 0},    {5, 20, 0}};
  const std::vector<ProjectedPoint> out = project_points(points, T_cam_velo, K, kKittiW, kKittiH);
  ASSERT_EQ(out.size(), 4u);

  for (const ProjectedPoint& p : out) {
    // KITTI's chain, straight from the calibration file.
    Eigen::Matrix4d R0_4 = Eigen::Matrix4d::Identity();
    R0_4.topLeftCorner<3, 3>() = R0_rect;
    Eigen::Matrix4d Tr_4 = Eigen::Matrix4d::Identity();
    Tr_4.topRows<3>() = Tr_velo_cam;
    const Eigen::Vector3d x = P2 * R0_4 * Tr_4 * points[p.index].cast<double>().homogeneous();
    ASSERT_GT(x.z(), 0) << "point " << p.index;
    EXPECT_NEAR(p.u, x.x() / x.z(), kPixelTolerance) << "point " << p.index;
    EXPECT_NEAR(p.v, x.y() / x.z(), kPixelTolerance) << "point " << p.index;
    // P2's third row is camera_02's z.
    EXPECT_NEAR(p.depth, x.z(), 1e-4) << "point " << p.index;
  }
  EXPECT_EQ(out[0].index, 0);
  EXPECT_EQ(out[3].index, 3);
}

// back_project

constexpr double kMeterTolerance = 1e-6;

// The principal point's ray is the optical axis: straight ahead at any depth.
TEST(BackProject, PrincipalPointIsOnTheAxis) {
  const Eigen::Vector3d X = back_project(320, 240, 10, simple_k());
  EXPECT_NEAR(X.x(), 0, kMeterTolerance);
  EXPECT_NEAR(X.y(), 0, kMeterTolerance);
  EXPECT_NEAR(X.z(), 10, kMeterTolerance);
}

// KnownPoint run backwards: x = (u - cx) * z / fx = (480 - 320) * 8 / 640 = 2,
// y = (v - cy) * z / fy = (180 - 240) * 8 / 480 = -1.
TEST(BackProject, KnownPixel) {
  const Eigen::Vector3d X = back_project(480, 180, 8, simple_k());
  EXPECT_NEAR(X.x(), 2, kMeterTolerance);
  EXPECT_NEAR(X.y(), -1, kMeterTolerance);
  EXPECT_NEAR(X.z(), 8, kMeterTolerance);
}

// The image corner is far off-axis: (-6, -6, 12) is 14.7 m from the camera.
// Its z must still be the depth, not the distance along the ray.
TEST(BackProject, DepthIsCameraZ) {
  const Eigen::Vector3d X = back_project(0, 0, 12, simple_k());
  EXPECT_NEAR(X.x(), -6, kMeterTolerance);
  EXPECT_NEAR(X.y(), -6, kMeterTolerance);
  EXPECT_NEAR(X.z(), 12, kMeterTolerance);
}

// Project camera-frame points with KITTI's K, then back-project each pixel at
// its depth: the original points come back.
TEST(BackProject, UndoesProjectPoints) {
  Eigen::Matrix3d K;
  K << 7.215377e+02, 0, 6.095593e+02,  //
      0, 7.215377e+02, 1.728540e+02,   //
      0, 0, 1;
  const std::vector<Eigen::Vector3f> points{{3, 1, 15}, {-4, 1.5f, 7}, {10, -0.5f, 40}};
  const std::vector<ProjectedPoint> out =
      project_points(points, Eigen::Isometry3d::Identity(), K, 1242, 375);
  ASSERT_EQ(out.size(), 3u);

  for (const ProjectedPoint& p : out) {
    const Eigen::Vector3d X = back_project(p.u, p.v, p.depth, K);
    const Eigen::Vector3d expected = points[p.index].cast<double>();
    EXPECT_NEAR((X - expected).norm(), 0, 1e-3) << "point " << p.index;
  }
}

}  // namespace
}  // namespace fusion_cpp
