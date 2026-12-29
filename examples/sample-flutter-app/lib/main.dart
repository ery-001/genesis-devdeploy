import 'package:flutter/material.dart';

// Set by adding a non-secret project variable named DART_DEFINE_GREETING.
const greeting = String.fromEnvironment(
  'GREETING',
  defaultValue: 'Hello from DevDeploy',
);

void main() => runApp(const SampleApp());

class SampleApp extends StatelessWidget {
  const SampleApp({super.key});

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'DevDeploy Flutter sample',
      home: Scaffold(
        appBar: AppBar(title: const Text('DevDeploy Flutter sample')),
        body: const Center(child: Text(greeting)),
      ),
    );
  }
}
