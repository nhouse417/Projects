#include <algorithm>
#include <chrono>

#include <cv_bridge/cv_bridge.hpp>
#include <opencv2/imgproc.hpp>
#include <sensor_msgs/point_cloud2_iterator.hpp>
#include <tf2_eigen/tf2_eigen.hpp>

#include "fusion_cpp/projection.hpp"
#include "fusion_cpp/projection_node.hpp"

namespace fusion_cpp {
namespace {

// OpenCV's TURBO colormap (blue, green, yellow, red) as a 256x1 BGR table.
// applyColorMap recolors a whole image, so run it once on the values 0..255
// and let each point look up its color by index.
cv::Mat turbo_colors() {
  cv::Mat gray(256, 1, CV_8UC1);
  for (int i = 0; i < 256; ++i) gray.at<uchar>(i) = static_cast<uchar>(i);
  cv::Mat colors;
  cv::applyColorMap(gray, colors, cv::COLORMAP_TURBO);
  return colors;
}

}  // namespace

ProjectionNode::ProjectionNode() : rclcpp::Node("projection") {
  max_depth_ = declare_parameter<double>("max_depth", 50.0);
  depth_colors_ = turbo_colors();

  tf_buffer_ = std::make_unique<tf2_ros::Buffer>(get_clock());
  tf_listener_ = std::make_shared<tf2_ros::TransformListener>(*tf_buffer_);

  overlay_pub_ = create_publisher<sensor_msgs::msg::Image>("/projection/overlay", 10);

  // Exact-time sync: the converter stamps the image, camera_info and scan of
  // one frame identically. A frame without a scan (0001, frames 177-180) never
  // completes and is dropped.
  image_sub_.subscribe(this, "/kitti/camera/image_raw");
  camera_info_sub_.subscribe(this, "/kitti/camera/camera_info");
  cloud_sub_.subscribe(this, "/kitti/velodyne/points");
  sync_ = std::make_unique<FrameSync>(image_sub_, camera_info_sub_, cloud_sub_, 10);
  // Not a lambda: message_filters can't deduce the arguments of one and fails
  // to compile ("no matching member function for call to 'addCallback'").
  sync_->registerCallback(&ProjectionNode::on_frame, this);

  log_timer_ = create_wall_timer(std::chrono::seconds(2), [this] { log_frames(); });
}

void ProjectionNode::on_frame(const sensor_msgs::msg::Image::ConstSharedPtr& image,
                              const sensor_msgs::msg::CameraInfo::ConstSharedPtr& camera_info,
                              const sensor_msgs::msg::PointCloud2::ConstSharedPtr& cloud) {
  ++frames_;

  // camera_info->k holds K row by row. The Map reads it in place as a row-major
  // 3x3; assigning it to a Matrix3d copies it into Eigen's usual column-major layout.
  const Eigen::Matrix3d K =
      Eigen::Map<const Eigen::Matrix<double, 3, 3, Eigen::RowMajor>>(camera_info->k.data());

  RCLCPP_INFO_ONCE(get_logger(), "K: fx %.2f fy %.2f cx %.2f cy %.2f, image %ux%u", K(0, 0),
                   K(1, 1), K(0, 2), K(1, 2), camera_info->width, camera_info->height);

  // tf_buffer_ data transformed so project_points can handle data correctly
  Eigen::Isometry3d t_cam_velo;
  try {
    t_cam_velo = tf2::transformToEigen(tf_buffer_->lookupTransform(
        image->header.frame_id, cloud->header.frame_id, tf2::TimePointZero));
  } catch (const tf2::TransformException& ex) {
    // At most every 2 s: at 10 Hz the frames before /tf_static arrives would flood the log.
    RCLCPP_WARN_THROTTLE(get_logger(), *get_clock(), 2000, "skipping frame: %s", ex.what());
    return;
  }

  sensor_msgs::PointCloud2ConstIterator<float> iter_x(*cloud, "x");
  sensor_msgs::PointCloud2ConstIterator<float> iter_y(*cloud, "y");
  sensor_msgs::PointCloud2ConstIterator<float> iter_z(*cloud, "z");
  std::vector<Eigen::Vector3f> points;
  points.reserve(cloud->width * cloud->height);

  for (; iter_x != iter_x.end(); ++iter_x, ++iter_y, ++iter_z) {
    points.emplace_back(*iter_x, *iter_y, *iter_z);
  }

  const std::vector<ProjectedPoint> projected_points = project_points(
      points, t_cam_velo, K, static_cast<int>(image->width), static_cast<int>(image->height));

  const cv_bridge::CvImagePtr img_ptr = cv_bridge::toCvCopy(image, "bgr8");

  for (const ProjectedPoint& p : projected_points) {
    const int point_color_index = std::clamp(static_cast<int>(p.depth / max_depth_ * 255), 0, 255);
    cv::circle(img_ptr->image, cv::Point(p.u, p.v), 1,
               depth_colors_.at<cv::Vec3b>(point_color_index), cv::FILLED);
  }

  // publish needs <sensor_msgs::msg::Image> so convert img_ptr
  overlay_pub_->publish(*img_ptr->toImageMsg());
}

void ProjectionNode::log_frames() {
  // Quiet while no frames come in, e.g. before the bag starts or after it ends.
  if (frames_ == logged_frames_) return;
  logged_frames_ = frames_;
  RCLCPP_INFO(get_logger(), "frames %zu", frames_);
}

}  // namespace fusion_cpp

int main(int argc, char** argv) {
  rclcpp::init(argc, argv);
  rclcpp::spin(std::make_shared<fusion_cpp::ProjectionNode>());
  rclcpp::shutdown();
  return 0;
}
