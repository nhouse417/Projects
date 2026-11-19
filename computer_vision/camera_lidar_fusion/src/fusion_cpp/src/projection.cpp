#include "fusion_cpp/projection.hpp"

namespace fusion_cpp {

std::vector<ProjectedPoint> project_points(const std::vector<Eigen::Vector3f>& points_velo,
                                           const Eigen::Isometry3d& T_cam_velo,
                                           const Eigen::Matrix3d& K, int image_w, int image_h) {
  std::vector<ProjectedPoint> result;

  for (std::size_t i = 0; i < points_velo.size(); i++) {
    const Eigen::Vector3d X = T_cam_velo * points_velo[i].cast<double>();
    if (!(X.z() > 0)) continue;

    const Eigen::Vector3d p = K * X;
    const float u = p.x() / p.z();
    const float v = p.y() / p.z();

    // u = W is one column past the last: a point's column is floor(u)
    if (!(u >= 0 && u < image_w && v >= 0 && v < image_h)) continue;

    result.push_back({u, v, static_cast<float>(X.z()), static_cast<int>(i)});
  }

  return result;
}

}  // namespace fusion_cpp
