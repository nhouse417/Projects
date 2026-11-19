cmake_minimum_required(VERSION 3.10)
project(fusion_cpp)

# C++17, as ROS 2 Jazzy uses. Named explicitly so compile_commands.json carries
# -std=c++17 and IntelliSense doesn't fall back to an older standard.
set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

if(CMAKE_COMPILER_IS_GNUCXX OR CMAKE_CXX_COMPILER_ID MATCHES "Clang")
  add_compile_options(-Wall -Wextra -Wpedantic)
endif()

find_package(ament_cmake REQUIRED)
find_package(Eigen3 REQUIRED)

# LiDAR -> image projection. Eigen only, so the tests link it without ROS.
add_library(projection src/projection.cpp)
target_include_directories(projection PUBLIC include)
target_link_libraries(projection PUBLIC Eigen3::Eigen)
target_compile_features(projection PUBLIC cxx_std_17)

if(BUILD_TESTING)
  # Not ament_add_gtest(); see detector_cpp/CMakeLists.txt for why.
  find_package(ament_cmake_gtest REQUIRED)
  find_package(GTest REQUIRED)

  add_executable(test_projection test/test_projection.cpp)
  target_link_libraries(test_projection projection GTest::gtest_main)
  ament_add_gtest_test(test_projection)
endif()

ament_package()
